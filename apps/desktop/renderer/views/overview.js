import { asArray, errorState, html, mount, prettyJson, statusClass, textValue } from "../lib/dom.js";
import { waitForJob } from "../lib/jobs.js";

function countryList(raw) {
  const items = [];
  if (Array.isArray(raw)) {
    items.push(...raw.map((item) => ({ ...item })));
  } else if (raw && typeof raw === "object") {
    for (const [group, value] of Object.entries(raw)) {
      if (!Array.isArray(value)) continue;
      for (const item of value) {
        if (item && typeof item === "object") items.push({ ...item, _group: group });
      }
    }
  }
  const seen = new Set();
  return items.filter((item) => {
    const id = Number(item.country_id ?? item.id);
    if (!Number.isSafeInteger(id) || seen.has(id)) return false;
    seen.add(id);
    return true;
  }).map((item) => ({ ...item, country_id: Number(item.country_id ?? item.id) }));
}

function eligibleCountries(raw) {
  return countryList(raw).filter((item) => {
    if (item.eligible === false || item.normal === false) return false;
    const type = String(item.country_type ?? item.type ?? item.kind ?? "").toLowerCase();
    if (/fallen|awaken|special|primitive|enclave|nomad|guardian/.test(type)) return false;
    return true;
  });
}

export async function showOverview(container, context, isCurrent) {
  const [statusResult, executionResult, modulesResult] = await Promise.allSettled([
    context.api.getStatus(),
    context.api.getExecution(),
    context.api.getModules(),
  ]);
  if (!isCurrent()) return;
  const status = statusResult.status === "fulfilled" ? statusResult.value : context.state.status;
  const execution = executionResult.status === "fulfilled" ? executionResult.value : null;
  const modules = modulesResult.status === "fulfilled" ? modulesResult.value : null;
  if (status) {
    context.state.status = status;
    context.state.session = status.session || context.state.session;
    if (Array.isArray(status.empires)) context.setEmpires(status.empires);
  }
  const session = status?.session || {};
  const empires = asArray(status?.empires, ["empires"]);
  const services = status?.services && typeof status.services === "object" ? status.services : {};
  const errors = Array.isArray(status?.errors)
    ? status.errors
    : status?.errors && typeof status.errors === "object"
      ? Object.entries(status.errors).map(([key, value]) => `${key}: ${typeof value === "string" ? value : prettyJson(value)}`)
      : [];
  const installedModules = asArray(modules, ["modules", "installed"]).filter((item) => item?.installed === true || item?.enabled === true);
  const countries = eligibleCountries(status?.available_countries);
  const selection = status?.empire_selection && typeof status.empire_selection === "object" ? status.empire_selection : {};
  const playerCandidates = countries.filter((country) => country.player === true || country.is_player === true || country.human_player === true || country._group === "player");
  const playerPool = playerCandidates.length ? playerCandidates : countries;
  const selectedPlayer = Number(selection.player_country_id ?? playerPool[0]?.country_id ?? 0);
  const aiIds = new Set((Array.isArray(selection.ai_country_ids) ? selection.ai_country_ids : []).map(Number));
  const aiCountries = countries.filter((country) => {
    if (country.country_id === selectedPlayer) return false;
    if (country.human_player === true || country._group === "player") return false;
    return country.ai_selectable !== false;
  });
  const excluded = countryList(status?.available_countries)
    .filter((country) => country?.eligible === false || country?.normal === false || country?.ai_selectable === false || country?.ineligible_reason)
    .slice(0, 8);
  const backendOk = context.state.backend.phase === "ready";

  mount(container, html`
    <div class="view-heading">
      <div><p class="eyebrow">COMMAND OVERVIEW</p><h2>${session.name || "统一平台指挥总览"}</h2><p>这里汇总当前游戏会话、托管范围、服务状态与最近运行证据。</p></div>
      <div class="view-actions">
        <span class="status-tag ${backendOk ? "good" : "warn"}"><span class="status-dot"></span>${backendOk ? "后端在线" : "后端未就绪"}</span>
        <button type="button" id="overview-reload-save" ${backendOk ? "" : "disabled"} title="重新观察当前存档并递增 observation epoch；不调用模型，不注入命令">重新载入存档</button>
        <button type="button" id="overview-connect" class="primary" ${backendOk ? "" : "disabled"}>连接游戏会话</button>
        <button type="button" id="overview-tick" class="primary" ${backendOk ? "" : "disabled"}>推进一次调度</button>
      </div>
    </div>
    <div class="metric-row">
      <div class="metric"><small>游戏时间</small><strong>${textValue(session.game_date)}</strong><span>${textValue(session.mode, "mode 未报告")}</span></div>
      <div class="metric"><small>帝国实例</small><strong>${empires.length}</strong><span>身份与可见性隔离</span></div>
      <div class="metric"><small>执行状态</small><strong>${textValue(execution?.status ?? execution?.state ?? session.execution_state, "—")}</strong><span>${execution?.authorized === true ? "已授权" : session.execution_authorized === true ? "会话已授权" : "以角色配置为准"}</span></div>
      <div class="metric"><small>已加载模块</small><strong>${installedModules.length}</strong><span>基础模块之外按需加载</span></div>
    </div>
    ${statusResult.status === "rejected" ? errorState(statusResult.reason) : ""}
    <div class="grid-main-side">
      <div class="stack">
        <section class="panel">
          <div class="panel-heading"><div><p class="kicker">GOVERNANCE SCOPE</p><h3>托管帝国选择</h3><p>选择由 OGAS 管理的帝国；这里只配置管理身份，不生成、夺取或改写游戏内国家。</p></div><span class="status-tag">${aiIds.size + (selection.manage_player ? 1 : 0)} selected</span></div>
          ${countries.length ? html`<form id="empire-selection-form">
            <label class="check-line"><input id="manage-player" type="checkbox" ${selection.manage_player === true ? "checked" : ""}>同时托管玩家帝国</label>
            <label>玩家国家<select id="player-country" ${selection.manage_player === true ? "" : "disabled"}>${playerPool.map((country) => html`<option value="${country.country_id}" ${country.country_id === selectedPlayer ? "selected" : ""}>${country.name || `国家 ${country.country_id}`} · ${country.country_id}</option>`)}</select></label>
            <p class="kicker">NORMAL AI COUNTRIES</p>
            <div class="list" id="ai-country-list">${aiCountries.map((country) => html`<label class="check-line"><input type="checkbox" data-ai-country="${country.country_id}" ${aiIds.has(country.country_id) ? "checked" : ""}> ${country.name || `国家 ${country.country_id}`} <small class="mono">#${country.country_id}</small>${country.country_type ? html` <span class="chip">${country.country_type}</span>` : ""}</label>`)}</div>
            <div class="button-row"><button type="submit" class="primary" id="apply-empire-selection" ${backendOk ? "" : "disabled"}>应用托管范围</button><span id="selection-state" class="hint"></span></div>
            <p class="field-note">普通 AI 国家数量由当前存档决定，没有固定上限。特殊、堕落、觉醒或不可托管国家会自动排除。</p>
            ${excluded.length ? html`<details class="details-block"><summary>被排除的国家（${excluded.length}）</summary><div class="list">${excluded.map((country) => html`<div class="list-row"><div><strong>${country.name || `国家 ${country.country_id}`}</strong><small>${country.country_type || "unknown"} · ${country.ineligible_reason || "not selectable"}</small></div><span class="status-tag bad">excluded</span></div>`)}</div></details>` : ""}
          </form>` : emptyState("尚无可托管国家", "当前还没有载入存档中的国家；这里不会创建虚构国家。")}
        </section>
        <section class="panel">
          <div class="panel-heading"><div><p class="kicker">SESSION AUTHORITY</p><h3>当前会话</h3><p>游戏日期、存档和授权都以本地平台记录为准。</p></div><span class="status-tag ${statusClass(session.mode)}">${textValue(session.mode, "unreported")}</span></div>
          <dl class="kv-list">
            <div><dt>会话</dt><dd>${textValue(session.name || context.state.settings?.session?.name)}</dd></div>
            <div><dt>Session ID</dt><dd class="mono">${textValue(session.session_id || context.state.settings?.session?.session_id)}</dd></div>
            <div><dt>游戏日期</dt><dd>${textValue(session.game_date)}</dd></div>
            <div><dt>存档</dt><dd class="mono">${textValue(session.save_path || context.state.settings?.session?.save_path)}</dd></div>
            <div><dt>游戏路径</dt><dd class="mono">${textValue(session.game_root || context.state.settings?.session?.game_root)}</dd></div>
            <div><dt>原生端点</dt><dd class="mono">${textValue(session.native_endpoint || context.state.settings?.session?.native_endpoint)}</dd></div>
            <div><dt>Observation epoch</dt><dd class="mono">${textValue(status?.observation_epoch ?? session.observation_epoch)}</dd></div>
          </dl>
          <div class="button-row"><button type="button" id="open-session-setup">编辑本机会话设置</button><button type="button" id="copy-status">复制状态 JSON</button></div>
        </section>
        <section class="panel">
          <div class="panel-heading"><div><p class="kicker">DEPARTMENT SERVICES</p><h3>服务健康</h3></div><span class="status-tag">${Object.keys(services).length} services</span></div>
          ${Object.keys(services).length ? html`<div class="list">${Object.entries(services).map(([name, value]) => {
            const state = typeof value === "string" ? value : value?.status || value?.state || (value?.ok === true ? "ok" : "unknown");
            return html`<div class="list-row"><div><strong>${name}</strong><small>${typeof value === "string" ? value : prettyJson(value)}</small></div><span class="status-tag ${statusClass(state)}">${state}</span></div>`;
          })}</div>` : html`<div class="empty-state"><strong>尚未报告服务</strong><p>服务列表为空时不构造模拟状态。</p></div>`}
        </section>
        ${errors.length ? html`<section class="panel"><div class="panel-heading"><div><p class="kicker">RUNTIME FAULTS</p><h3>需要处理的问题</h3></div><span class="status-tag bad">${errors.length}</span></div><div class="list">${errors.map((error) => html`<div class="notice error">${typeof error === "string" ? error : prettyJson(error)}</div>`)}</div></section>` : ""}
      </div>
      <div class="stack">
        <section class="panel">
          <div class="panel-heading"><div><p class="kicker">EMPIRE ROSTER</p><h3>帝国角色</h3></div><span class="status-tag">${empires.length}</span></div>
          ${empires.length ? html`<div class="list">${empires.map((empire) => html`<button type="button" class="empire-button" data-open-empire="${empire.country_id ?? empire.id}"><strong>${empire.name || `帝国 ${empire.country_id}`}</strong><small>country ${empire.country_id ?? empire.id} · ${empire.enabled === false ? "停用" : "启用"}</small></button>`)}</div>` : html`<div class="empty-state"><strong>还没有帝国实例</strong><p>前往“帝国与角色”建立国家映射，或检查会话配置。</p></div>`}
        </section>
        <section class="panel">
          <div class="panel-heading"><div><p class="kicker">RAW CONTRACT</p><h3>状态证据</h3></div></div>
          <details class="details-block"><summary>查看 /status 原始响应</summary><pre>${prettyJson(status)}</pre></details>
          <details class="details-block"><summary>查看 /execution 原始响应</summary><pre>${prettyJson(execution, "尚无执行快照")}</pre></details>
        </section>
      </div>
    </div>`);

  document.getElementById("open-session-setup")?.addEventListener("click", context.openSetup);
  const managePlayer = document.getElementById("manage-player");
  const playerCountry = document.getElementById("player-country");
  const syncPlayerChoice = () => {
    if (!playerCountry) return;
    playerCountry.disabled = managePlayer?.checked !== true;
    const selected = Number(playerCountry.value);
    document.querySelectorAll("[data-ai-country]").forEach((input) => {
      const isPlayer = Number(input.dataset.aiCountry) === selected;
      input.disabled = isPlayer;
      if (isPlayer) input.checked = false;
    });
  };
  managePlayer?.addEventListener("change", syncPlayerChoice);
  playerCountry?.addEventListener("change", syncPlayerChoice);
  syncPlayerChoice();
  document.getElementById("empire-selection-form")?.addEventListener("submit", async (event) => {
    event.preventDefault();
    const button = document.getElementById("apply-empire-selection");
    const stateNode = document.getElementById("selection-state");
    button.disabled = true;
    stateNode.textContent = "正在保存托管范围…";
    try {
      await context.api.updateEmpireSelection({
        manage_player: managePlayer.checked,
        player_country_id: managePlayer.checked ? Number(playerCountry.value) : null,
        ai_country_ids: [...document.querySelectorAll("[data-ai-country]:checked")].map((input) => Number(input.dataset.aiCountry)),
      });
      context.toast("托管范围已更新；未生成或修改游戏内国家");
      await context.refresh();
    } catch (error) {
      stateNode.textContent = `保存失败：${error.message}`;
      button.disabled = false;
    }
  });
  document.querySelectorAll("[data-open-empire]").forEach((button) => {
    button.addEventListener("click", () => {
      context.selectEmpire(button.dataset.openEmpire);
      context.navigate("empires");
    });
  });
  document.getElementById("copy-status")?.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(prettyJson(status));
      context.toast("状态 JSON 已复制");
    } catch {
      context.toast("无法写入剪贴板", true);
    }
  });
  document.getElementById("overview-tick")?.addEventListener("click", async (event) => {
    const button = event.currentTarget;
    button.disabled = true;
    button.textContent = "推进中…";
    try {
      await context.api.tick();
      context.toast("调度已推进");
      await context.rerender();
    } catch (error) {
      context.toast(`推进失败：${error.message}`, true);
      button.disabled = false;
      button.textContent = "推进一次调度";
    }
  });
  document.getElementById("overview-connect")?.addEventListener("click", async (event) => {
    const button = event.currentTarget;
    button.disabled = true;
    button.textContent = "正在连接…";
    try {
      const accepted = await context.api.connectGame();
      const result = await waitForJob(context.api, accepted, { timeoutMs: 30_000 });
      const runtime = result?.runtime || result;
      const connected = runtime?.connected === true || runtime?.session?.connected === true || Boolean(runtime?.game_version || runtime?.build);
      if (!connected) throw new Error("连接任务完成，但后端未报告可用游戏运行时");
      context.toast("游戏会话连接完成");
      await context.refresh();
    } catch (error) {
      context.toast(`连接失败：${error.message}`, true);
      button.disabled = false;
      button.textContent = "连接游戏会话";
    }
  });
  document.getElementById("overview-reload-save")?.addEventListener("click", async (event) => {
    const button = event.currentTarget;
    button.disabled = true;
    button.textContent = "正在重新载入…";
    try {
      const accepted = await context.api.reloadSave();
      const result = accepted?.job ? await waitForJob(context.api, accepted, { timeoutMs: 60_000 }) : accepted;
      context.toast(`存档已重载 · observation epoch ${result?.observation_epoch ?? result?.epoch ?? "updated"}`);
      await context.refresh();
    } catch (error) {
      context.toast(`存档重载失败：${error.message}`, true);
      button.disabled = false;
      button.textContent = "重新载入存档";
    }
  });
}
