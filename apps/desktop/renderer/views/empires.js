import {
  asArray,
  emptyState,
  errorState,
  formatDate,
  html,
  mount,
  percentage,
  prettyJson,
  statusClass,
  textValue,
} from "../lib/dom.js";

const ROLE_LABELS = {
  supreme_leader: "最高领袖",
  supreme: "最高领袖",
  economy: "经济与内政",
  diplomacy: "外交",
  military: "军事",
  coordinator: "HIMA 协调器",
};
const ROLE_ORDER = ["supreme_leader", "supreme", "economy", "diplomacy", "military", "coordinator"];
const CORE_ROLES = ["supreme_leader", "economy", "diplomacy", "military", "coordinator"];
let activeTab = "config";

function empireId(empire) {
  return Number(empire?.country_id ?? empire?.id);
}

function roleEntries(config) {
  const roles = config?.roles && typeof config.roles === "object" ? config.roles : {};
  const entries = Object.entries(roles);
  for (const required of ROLE_ORDER) {
    if (required === "supreme_leader" && roles.supreme && !roles.supreme_leader) continue;
    if (required === "supreme" && roles.supreme_leader) continue;
    if (!(required in roles)) entries.push([required, {}]);
  }
  const rank = (name) => {
    const index = ROLE_ORDER.indexOf(name);
    return index === -1 ? ROLE_ORDER.length + name.localeCompare(name) : index;
  };
  return entries.sort(([a], [b]) => rank(a) - rank(b));
}

function expertsWithSlots(config) {
  const experts = Array.isArray(config?.experts) ? config.experts.filter((item) => item && typeof item === "object") : [];
  const rows = experts.map((item, index) => ({ ...item, _index: index }));
  while (rows.length < 3) rows.push({ expert_id: "", model: {}, _index: -1 });
  return rows;
}

function missingConfig(config) {
  const roles = config?.roles && typeof config.roles === "object" ? config.roles : {};
  const warnings = [];
  for (const role of CORE_ROLES) {
    const value = role === "supreme_leader" ? (roles.supreme_leader || roles.supreme) : roles[role];
    if (!value?.model?.base_url || !value?.model?.model) warnings.push(`${ROLE_LABELS[role]}缺少端点或模型 ID`);
  }
  const experts = Array.isArray(config?.experts) ? config.experts : [];
  const complete = experts.filter((item) => item?.expert_id && item?.model?.base_url && item?.model?.model);
  if (complete.length < 3) warnings.push(`HIMA 需要 3 个独立专家；当前完整 ${complete.length}/3`);
  const ids = complete.map((item) => String(item.expert_id));
  const models = complete.map((item) => String(item.model.model));
  if (new Set(ids).size !== ids.length) warnings.push("专家 ID 必须互不相同");
  if (new Set(models).size !== models.length) warnings.push("三个专家必须使用不同的模型 ID");
  return warnings;
}

function messageContent(message) {
  const content = message?.content ?? message?.text ?? message?.message ?? "";
  if (Array.isArray(content)) {
    return content.map((part) => typeof part === "string" ? part : part?.text || part?.content || "").join("\n");
  }
  if (content && typeof content === "object") return prettyJson(content);
  return String(content);
}

function planArray(payload) {
  return asArray(payload, ["plans", "items", "history"]).map((entry) => {
    const plan = entry?.plan && typeof entry.plan === "object" ? entry.plan : entry;
    return {
      ...plan,
      role: entry?.role ?? plan?.role,
      plan_id: entry?.plan_id ?? plan?.plan_id,
      status: entry?.status ?? plan?.status,
      updated_at: entry?.updated_at ?? plan?.updated_at,
    };
  });
}

function renderRoleCard(role, roleConfig) {
  const model = roleConfig?.model && typeof roleConfig.model === "object" ? roleConfig.model : {};
  const label = ROLE_LABELS[role] || role;
  return html`<article class="role-card" data-role-card="${role}">
    <header><h4>${label}</h4><span class="chip on mono">${role}</span></header>
    <div class="two-fields">
      <label>端点<input data-field="base_url" value="${model.base_url || ""}" placeholder="http(s)://…" autocomplete="off"></label>
      <label>模型 ID<input data-field="model" value="${model.model || ""}" placeholder="model-id" autocomplete="off"></label>
    </div>
    <div class="two-fields">
      <label>Provider<input data-field="provider" value="${model.provider || "openai"}" autocomplete="off"></label>
      <label>Transport<input data-field="transport" value="${model.transport || "responses"}" autocomplete="off"></label>
    </div>
    <label>API 密钥<input data-field="api_key" type="password" value="" placeholder="${model.has_api_key || model.api_key ? "后端已有密钥；留空保持不变" : "输入该角色独立密钥"}" autocomplete="new-password"></label>
    <label class="check-line"><input data-field="use_saved_key" type="checkbox" ${roleConfig?._use_saved_key ? "checked" : ""}>使用本机安全存储中的密钥</label>
    <label>Reasoning effort<select data-field="reasoning_effort"><option value="low" ${(roleConfig?.reasoning_effort || model.reasoning_effort) === "low" ? "selected" : ""}>low</option><option value="medium" ${(roleConfig?.reasoning_effort || model.reasoning_effort) === "medium" ? "selected" : ""}>medium</option><option value="high" ${(roleConfig?.reasoning_effort || model.reasoning_effort) === "high" ? "selected" : ""}>high</option></select></label>
    <label>System prompt<textarea data-field="system_prompt" rows="4">${roleConfig?.system_prompt || ""}</textarea></label>
  </article>`;
}

function renderExpertRow(expert, index) {
  const model = expert?.model && typeof expert.model === "object" ? expert.model : {};
  return html`<article class="role-card" data-expert-card="${index}" data-original-index="${expert?._index ?? -1}">
    <header><h4>专家 ${index + 1}</h4><span class="chip mono">${expert?.expert_id || "未命名"}</span></header>
    <div class="two-fields">
      <label>Expert ID<input data-field="expert_id" value="${expert?.expert_id || ""}" placeholder="unique-expert-id" autocomplete="off"></label>
      <label>模型 ID<input data-field="model" value="${model.model || ""}" placeholder="model-id" autocomplete="off"></label>
    </div>
    <label>独立端点<input data-field="base_url" value="${model.base_url || ""}" placeholder="http(s)://…" autocomplete="off"></label>
    <div class="two-fields">
      <label>Provider<input data-field="provider" value="${model.provider || "openai"}" autocomplete="off"></label>
      <label>Transport<input data-field="transport" value="${model.transport || "responses"}" autocomplete="off"></label>
    </div>
    <label>专家 API 密钥<input data-field="api_key" type="password" value="" placeholder="${model.has_api_key || model.api_key ? "后端已有密钥；留空保持不变" : "可留空以稍后完成"}" autocomplete="new-password"></label>
  </article>`;
}

async function renderConfig(host, empire, context, isCurrent) {
  host.innerHTML = `<div class="view-loading"><span class="spinner"></span>正在读取帝国配置…</div>`;
  let config;
  try {
    config = await context.api.getEmpireConfig(empireId(empire));
  } catch (error) {
    if (isCurrent()) host.innerHTML = errorState(error);
    return;
  }
  if (!isCurrent()) return;
  if (!config || typeof config !== "object") config = {};
  const localModel = context.state.settings?.model;
  if (localModel?.base_url && localModel?.model) {
    config = structuredClone(config);
    config.roles = config.roles && typeof config.roles === "object" ? config.roles : {};
    const coordinator = config.roles.coordinator && typeof config.roles.coordinator === "object" ? config.roles.coordinator : {};
    if (!coordinator.model?.base_url || !coordinator.model?.model) {
      coordinator.model = {
        base_url: localModel.base_url,
        model: localModel.model,
        provider: localModel.provider || "openai",
        transport: localModel.transport || "responses",
        ...(context.state.settings?.hasModelApiKey ? { has_api_key: true } : {}),
      };
      coordinator._use_saved_key = context.state.settings?.hasModelApiKey === true;
      coordinator.system_prompt = coordinator.system_prompt || "Coordinate the independent expert proposals into one executable plan.";
      coordinator.reasoning_effort = coordinator.reasoning_effort || "low";
      config.roles.coordinator = coordinator;
    }
  }
  const warnings = missingConfig(config);
  const execution = config.execution_availability && typeof config.execution_availability === "object"
    ? config.execution_availability
    : context.state.status?.execution;
  const nativeAllowed = execution?.native_4_5_2?.authorized === true || execution?.native_4_5_2?.available === true;
  const roles = roleEntries(config);
  const experts = expertsWithSlots(config);
  mount(host, html`
    ${warnings.length ? html`<div class="notice"><strong>配置尚未完整</strong><ul>${warnings.map((warning) => html`<li>${warning}</li>`)}</ul><p>允许保存未完成配置；平台状态会持续显示相应警告。</p></div>` : html`<div class="notice"><strong>角色与专家配置完整</strong><p>HIMA 使用三个独立专家模型，再由协调器整合建议。</p></div>`}
    <form id="empire-config-form">
      <section class="panel">
        <div class="panel-heading"><div><p class="kicker">ROLE ENDPOINTS</p><h3>帝国角色</h3><p>每个角色可独立指定端点与模型；协调器负责合并专家提案。</p></div><span class="status-tag">${roles.length} roles</span></div>
        <div class="role-grid">${roles.map(([role, value]) => renderRoleCard(role, value))}</div>
      </section>
      <section class="panel" style="margin-top:14px">
        <div class="panel-heading"><div><p class="kicker">HIMA EXPERT POOL</p><h3>三个独立专家</h3><p>必须使用不同的模型调用配置；这里不把一个模型包装成三种角色扮演。</p></div><span class="status-tag ${experts.filter((item) => item.expert_id && item.model?.base_url && item.model?.model).length >= 3 ? "good" : "warn"}">${experts.filter((item) => item.expert_id && item.model?.base_url && item.model?.model).length} / 3 complete</span></div>
        <div class="role-grid">${experts.slice(0, 3).map(renderExpertRow)}</div>
      </section>
      <section class="panel" style="margin-top:14px">
        <div class="panel-heading"><div><p class="kicker">AUTHORIZATION</p><h3>执行范围</h3></div><span class="status-tag ${config.execution_authorized === true ? "good" : "warn"}">${config.execution_authorized === true ? "已授权" : "未授权"}</span></div>
        <label class="check-line"><input id="execution-authorized" type="checkbox" ${config.execution_authorized === true ? "checked" : ""}>允许该帝国的已配置动作进入执行调度</label>
        <label>允许动作（每行一个）<textarea id="allowed-actions" rows="6">${asArray(config.allowed_actions, ["allowed_actions"]).join("\n") || (Array.isArray(config.allowed_actions) ? config.allowed_actions.join("\n") : "")}</textarea></label>
        <div class="notice ${nativeAllowed ? "" : "error"}"><strong>Windows 4.5.2 原生命令：${nativeAllowed ? "当前报告可用" : "尚未验证，界面保持禁用"}</strong><p>${nativeAllowed ? "仍需遵守会话授权、角色权限与执行核验。" : "没有已验证的 Windows 4.5.2 命令执行链。客户端不会把计划提交伪装成实际执行。"}</p></div>
        <div class="button-row"><button class="primary" type="submit" id="save-empire-config">保存角色与专家配置</button><span class="hint" id="config-save-state"></span></div>
      </section>
    </form>`);

  const form = document.getElementById("empire-config-form");
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const submit = document.getElementById("save-empire-config");
    const stateNode = document.getElementById("config-save-state");
    submit.disabled = true;
    submit.textContent = "保存中…";
    stateNode.textContent = "正在保存配置…";
    const next = structuredClone(config);
    next.roles = next.roles && typeof next.roles === "object" ? next.roles : {};
    const savedKeyRoles = [];
    for (const card of form.querySelectorAll("[data-role-card]")) {
      const role = card.dataset.roleCard;
      const existing = next.roles[role] && typeof next.roles[role] === "object" ? next.roles[role] : {};
      const model = existing.model && typeof existing.model === "object" ? { ...existing.model } : {};
      for (const field of ["base_url", "model", "provider", "transport"]) {
        const input = card.querySelector(`[data-field="${field}"]`);
        if (input) model[field] = input.value.trim();
      }
      const apiKey = card.querySelector('[data-field="api_key"]')?.value.trim();
      if (apiKey) model.api_key = apiKey;
      if (card.querySelector('[data-field="use_saved_key"]')?.checked) savedKeyRoles.push(role);
      existing.model = model;
      existing.system_prompt = card.querySelector('[data-field="system_prompt"]')?.value || "";
      existing.reasoning_effort = card.querySelector('[data-field="reasoning_effort"]')?.value || "low";
      delete existing._use_saved_key;
      next.roles[role] = existing;
    }
    const originalExperts = Array.isArray(config.experts) ? config.experts : [];
    next.experts = [];
    for (const card of form.querySelectorAll("[data-expert-card]")) {
      const originalIndex = Number(card.dataset.originalIndex);
      const expertId = card.querySelector('[data-field="expert_id"]')?.value.trim();
      const baseUrl = card.querySelector('[data-field="base_url"]')?.value.trim();
      const modelId = card.querySelector('[data-field="model"]')?.value.trim();
      if (!expertId && !baseUrl && !modelId) continue;
      const existing = originalIndex >= 0 && originalExperts[originalIndex]
        ? structuredClone(originalExperts[originalIndex])
        : {};
      const model = existing.model && typeof existing.model === "object" ? { ...existing.model } : {};
      model.base_url = baseUrl;
      model.model = modelId;
      model.provider = card.querySelector('[data-field="provider"]')?.value.trim() || "openai";
      model.transport = card.querySelector('[data-field="transport"]')?.value.trim() || "responses";
      const key = card.querySelector('[data-field="api_key"]')?.value.trim();
      if (key) model.api_key = key;
      existing.expert_id = expertId;
      existing.model = model;
      next.experts.push(existing);
    }
    next.execution_authorized = document.getElementById("execution-authorized")?.checked === true;
    next.allowed_actions = document.getElementById("allowed-actions").value.split(/\r?\n/).map((value) => value.trim()).filter(Boolean);
    const completeExperts = next.experts.filter((item) => item.expert_id && item.model?.base_url && item.model?.model);
    const duplicateExpertIds = completeExperts.map((item) => item.expert_id).filter((id, index, list) => list.indexOf(id) !== index);
    const duplicateModels = completeExperts.map((item) => item.model.model).filter((id, index, list) => list.indexOf(id) !== index);
    if (duplicateExpertIds.length || duplicateModels.length) {
      stateNode.textContent = "专家 ID 与模型 ID 必须各自唯一；未提交后端。";
      submit.disabled = false;
      submit.textContent = "保存角色与专家配置";
      return;
    }
    try {
      const response = await context.api.saveEmpireConfig(empireId(empire), next, { savedKeyRoles });
      if (!isCurrent()) return;
      const warningsAfter = missingConfig(response?.config || next);
      stateNode.textContent = warningsAfter.length ? `已保存；仍有 ${warningsAfter.length} 项警告` : "配置已保存";
      context.toast(warningsAfter.length ? "配置已保存，仍有警告" : "帝国配置已保存");
      await renderConfig(host, empire, context, isCurrent);
    } catch (error) {
      stateNode.textContent = `保存失败：${error.message}`;
      context.toast(`配置保存失败：${error.message}`, true);
      submit.disabled = false;
      submit.textContent = "保存角色与专家配置";
    }
  });
}

function roleOptions() {
  return ["supreme_leader", "economy", "diplomacy", "military"].map((role) => ({
    value: role,
    label: ROLE_LABELS[role] || role,
  }));
}

async function renderChat(host, empire, context, isCurrent) {
  host.innerHTML = `<div class="view-loading"><span class="spinner"></span>正在读取会话历史…</div>`;
  let config = {};
  let payload;
  try {
    [config, payload] = await Promise.all([
      context.api.getEmpireConfig(empireId(empire)),
      context.api.getChat(empireId(empire)),
    ]);
  } catch (error) {
    if (isCurrent()) host.innerHTML = errorState(error);
    return;
  }
  if (!isCurrent()) return;
  const messages = asArray(payload, ["messages", "history", "chat"]);
  const queued = payload?.queued_job || payload?.job || null;
  const options = roleOptions(config);
  mount(host, html`<div class="grid-main-side">
    <section class="panel">
      <div class="panel-heading"><div><p class="kicker">DEPARTMENT CHAT</p><h3>${empire.name} · 指挥对话</h3><p>指令会进入所选部门的任务队列；受理后结果会出现在对话历史中。</p></div><span class="status-tag ${queued ? "warn" : "good"}">${queued ? "排队中" : "空闲"}</span></div>
      <div class="chat-log" id="empire-chat-log">${messages.length ? messages.map((message) => {
        const role = message.role || message.application || message.author || "assistant";
        const cssRole = ["user", "human", "player"].includes(role) ? "user" : role === "tool" ? "tool" : "assistant";
        return html`<article class="chat-message ${cssRole}"><header><strong>${message.application || message.role || message.author || "assistant"}</strong><time>${formatDate(message.created_at || message.timestamp)}</time></header><p>${messageContent(message)}</p>${message.metadata || message.evidence ? html`<details class="details-block"><summary>证据与元数据</summary><pre>${prettyJson(message.evidence || message.metadata)}</pre></details>` : ""}</article>`;
      }) : emptyState("还没有对话历史", "从下方选择角色并发送第一条指令。")}</div>
      <form class="composer" id="chat-form">
        <div class="two-fields"><label>对话角色<select id="chat-role">${options.map((option) => html`<option value="${option.value}">${option.label}</option>`)}</select></label><label>排队状态<output id="chat-send-state" class="hint">等待输入</output></label></div>
        <label>消息<textarea id="chat-message" required placeholder="描述目标、约束和期望的计划输出…"></textarea></label>
        <div class="button-row"><button type="submit" id="chat-send" class="primary">发送给角色</button><button type="button" id="chat-reload">刷新历史</button></div>
      </form>
    </section>
    <aside class="stack">
      <section class="panel"><div class="panel-heading"><div><p class="kicker">QUEUE</p><h3>当前任务</h3></div></div>${queued ? html`<dl class="kv-list"><div><dt>Job</dt><dd class="mono">${textValue(queued.job_id || queued.id || queued)}</dd></div><div><dt>State</dt><dd><span class="status-tag ${statusClass(queued.status || queued.state)}">${textValue(queued.status || queued.state, "queued")}</span></dd></div><div><dt>Role</dt><dd>${textValue(queued.role)}</dd></div></dl>` : html`<p class="hint">当前没有由本次页面提交的排队任务。</p>`}<details class="details-block"><summary>原始入队响应</summary><pre>${prettyJson(payload?.queued_job || payload?.job, "无 job")}</pre></details></section>
      <section class="panel"><div class="panel-heading"><div><p class="kicker">ROUTING</p><h3>可对话部门</h3></div></div><div class="chip-row">${options.map((option) => html`<span class="chip">${option.label}</span>`)}</div><p class="hint">HIMA 专家与协调器由部门规划周期调用，不在聊天中分别扮演或直接回话。</p></section>
    </aside>
  </div>`);
  const log = document.getElementById("empire-chat-log");
  if (log) log.scrollTop = log.scrollHeight;
  document.getElementById("chat-reload")?.addEventListener("click", () => renderChat(host, empire, context, isCurrent));
  document.getElementById("chat-form")?.addEventListener("submit", async (event) => {
    event.preventDefault();
    const message = document.getElementById("chat-message").value.trim();
    if (!message) return;
    const role = document.getElementById("chat-role").value;
    const button = document.getElementById("chat-send");
    const stateNode = document.getElementById("chat-send-state");
    button.disabled = true;
    button.textContent = "提交中…";
    stateNode.textContent = "正在提交到部门队列…";
    try {
      const result = await context.api.sendChat(empireId(empire), { role, message });
      if (!isCurrent()) return;
      const job = result?.queued_job || result?.job;
      stateNode.textContent = job ? `已受理：${job.job_id || job.id || "queued"}` : "后端已受理";
      context.toast("部门已接受指令");
      document.getElementById("chat-message").value = "";
      await renderChat(host, empire, context, isCurrent);
    } catch (error) {
      if (!isCurrent()) return;
      stateNode.textContent = `提交失败：${error.message}`;
      button.disabled = false;
      button.textContent = "发送给角色";
    }
  });
}

function planCard(plan) {
  const id = plan.plan_id || plan.id || "—";
  const tasks = Array.isArray(plan.tasks) ? plan.tasks : [];
  return html`<article class="plan-card">
    <header><h4>${plan.title || plan.objective || `计划 ${id}`}</h4><span class="status-tag ${statusClass(plan.status || plan.state)}">${textValue(plan.status || plan.state, "unknown")}</span></header>
    <p>${plan.summary || plan.objective || plan.notes || plan.reasoning || "暂无计划摘要。"}</p>
    <dl class="kv-list"><div><dt>Plan ID</dt><dd class="mono">${id}</dd></div><div><dt>部门</dt><dd>${textValue(plan.role)}</dd></div><div><dt>更新时间</dt><dd>${formatDate(plan.updated_at || plan.created_at)}</dd></div><div><dt>任务</dt><dd>${tasks.length}</dd></div></dl>
    ${tasks.length ? html`<div class="list" style="margin-top:10px">${tasks.map((task) => html`<div class="list-row"><div><strong>${task.title || task.node_id || "任务"}</strong><small>${task.objective || task.action?.action_type || ""} · ${task.due || "未定时"}</small></div><span class="status-tag ${statusClass(task.state)}">${textValue(task.state, "planned")}</span></div>`)}</div>` : ""}
    <details class="details-block"><summary>结构化计划与执行状态</summary><pre>${prettyJson(plan)}</pre></details>
  </article>`;
}

async function renderPlans(host, empire, context, isCurrent) {
  let payload;
  try {
    payload = await context.api.getPlans(empireId(empire));
  } catch (error) {
    if (isCurrent()) host.innerHTML = errorState(error);
    return;
  }
  if (!isCurrent()) return;
  const plans = planArray(payload);
  const setupErrors = asArray(payload, ["config_setup_errors"]);
  mount(host, html`<div class="grid-main-side">
    <section class="panel">
      <div class="panel-heading"><div><p class="kicker">PLAN BOOK</p><h3>计划与行动队列</h3><p>计划保存与执行状态分离；提交计划不代表原生动作已经完成。</p></div><span class="status-tag">${plans.length} plans</span></div>
      <div id="plan-list" class="list">${plans.length ? plans.map(planCard) : emptyState("尚无计划", "向经济、外交或军事部门发送有明确目标的指令后，由 HIMA 规划周期生成计划。")}</div>
    </section>
    <aside class="panel">
      <div class="panel-heading"><div><p class="kicker">PLAN AUTHORITY</p><h3>计划由部门生成</h3></div></div>
      <p class="hint">计划由所选部门在战略周期中生成并保存。这里负责查看、审计和执行状态，不直接改写计划。</p>
      <div class="button-row"><button type="button" id="plan-open-chat" class="primary">打开部门对话</button></div>
      ${setupErrors.length ? html`<div class="notice error"><strong>规划配置尚未完整</strong><ul>${setupErrors.map((item) => html`<li>${typeof item === "string" ? item : JSON.stringify(item)}</li>`)}</ul></div>` : ""}
      <details class="details-block"><summary>原始计划响应</summary><pre>${prettyJson(payload)}</pre></details>
    </aside>
  </div>`);
  document.getElementById("plan-open-chat")?.addEventListener("click", () => {
    activeTab = "chat";
    context.rerender();
  });
}

async function renderHistory(host, empire, context, isCurrent) {
  host.innerHTML = `<div class="view-loading"><span class="spinner"></span>正在合并历史记录…</div>`;
  let chat;
  let plans;
  try {
    [chat, plans] = await Promise.all([
      context.api.getChat(empireId(empire)),
      context.api.getPlans(empireId(empire)),
    ]);
  } catch (error) {
    if (isCurrent()) host.innerHTML = errorState(error);
    return;
  }
  if (!isCurrent()) return;
  const messages = asArray(chat, ["messages", "history", "chat"]).map((message) => ({
    type: "chat",
    time: message.created_at || message.timestamp,
    title: message.role || message.author || "message",
    detail: messageContent(message),
    raw: message,
  }));
  const planEntries = planArray(plans).map((plan) => ({
    type: "plan",
    time: plan.updated_at || plan.created_at,
    title: plan.title || plan.objective || plan.plan_id || plan.id || "plan",
    detail: plan.status || plan.state || "计划记录",
    raw: plan,
  }));
  const timeline = [...messages, ...planEntries].sort((a, b) => {
    const left = Date.parse(a.time || "") || 0;
    const right = Date.parse(b.time || "") || 0;
    return right - left;
  });
  mount(host, html`<section class="panel">
    <div class="panel-heading"><div><p class="kicker">AUDIT TRAIL</p><h3>${empire.name} · 会话与计划历史</h3><p>按现有 chat 与 plans 端点合并，不引入第二套历史数据库。</p></div><span class="status-tag">${timeline.length}</span></div>
    ${timeline.length ? html`<div class="timeline">${timeline.map((entry) => html`<article class="timeline-item"><small>${entry.type === "chat" ? "CHAT" : "PLAN"} · ${formatDate(entry.time)}</small><strong style="display:block;margin-top:4px">${entry.title}</strong><p class="hint">${entry.detail}</p><details class="details-block"><summary>审计记录</summary><pre>${prettyJson(entry.raw)}</pre></details></article>`)}</div>` : emptyState("尚无历史记录", "该帝国还没有消息或计划。")}
  </section>`);
}

async function loadActiveTab(host, empire, context, isCurrent) {
  if (activeTab === "chat") return renderChat(host, empire, context, isCurrent);
  if (activeTab === "plans") return renderPlans(host, empire, context, isCurrent);
  if (activeTab === "history") return renderHistory(host, empire, context, isCurrent);
  return renderConfig(host, empire, context, isCurrent);
}

export async function showEmpires(container, context, isCurrent) {
  let empires = context.state.empires;
  if (!Array.isArray(empires) || !empires.length) {
    try {
      empires = asArray(await context.api.listEmpires(), ["empires"]);
      context.setEmpires(empires);
    } catch (error) {
      if (!isCurrent()) return;
      mount(container, html`<div class="view-heading"><div><p class="eyebrow">EMPIRE CONTROL</p><h2>帝国与角色</h2></div></div>${errorState(error)}`);
      return;
    }
  }
  if (!isCurrent()) return;
  empires = context.state.empires;
  const empire = context.selectedEmpire();
  mount(container, html`
    <div class="view-heading"><div><p class="eyebrow">EMPIRE CONTROL</p><h2>帝国身份与角色配置</h2><p>每个帝国维护独立的角色、专家、计划与对话历史。配置不完整时允许保存，并在平台状态中保留警告。</p></div><div class="view-actions"><span class="status-tag">${empires.length} empires</span><button type="button" id="toggle-create-empire" class="primary">建立国家映射</button></div></div>
    <section class="panel" id="create-empire-panel" hidden>
      <div class="panel-heading"><div><p class="kicker">NEW EMPIRE MAPPING</p><h3>绑定真实国家实例</h3></div></div>
      <form id="create-empire-form"><div class="three-fields">
        <label>country_id<input id="new-empire-id" type="number" min="0" step="1" required></label>
        <label>名称<input id="new-empire-name" required maxlength="120"></label>
        <label class="check-line" style="margin-top:34px"><input id="new-empire-enabled" type="checkbox" checked>启用</label>
      </div><div class="button-row"><button type="submit" class="primary">建立映射</button><span id="create-empire-state" class="hint"></span></div></form>
    </section>
    ${empires.length ? html`
      <div class="empire-layout">
        <aside class="empire-list">${empires.map((item) => {
          const id = empireId(item);
          return html`<button type="button" class="empire-button ${empire && id === empireId(empire) ? "active" : ""}" data-empire-id="${id}"><strong>${item.name || `帝国 ${id}`}</strong><small>country ${id} · ${item.enabled === false ? "停用" : "启用"}</small></button>`;
        })}</aside>
        <section class="panel" style="min-width:0">
          <div class="panel-heading"><div><p class="kicker">SELECTED EMPIRE</p><h3>${empire?.name || "未选择"}</h3><p>country ${empire ? empireId(empire) : "—"}</p></div><span class="status-tag ${empire?.enabled === false ? "bad" : "good"}">${empire?.enabled === false ? "disabled" : "enabled"}</span></div>
          <div class="tabs" role="tablist">
            <button type="button" class="tab ${activeTab === "config" ? "active" : ""}" data-tab="config">角色与专家</button>
            <button type="button" class="tab ${activeTab === "chat" ? "active" : ""}" data-tab="chat">指挥对话</button>
            <button type="button" class="tab ${activeTab === "plans" ? "active" : ""}" data-tab="plans">计划</button>
            <button type="button" class="tab ${activeTab === "history" ? "active" : ""}" data-tab="history">历史</button>
          </div>
          <div id="empire-tab-content" style="margin-top:14px"></div>
        </section>
      </div>` : emptyState("尚无帝国映射", "使用“建立国家映射”绑定游戏内的真实 country_id。")}
  `);

  document.getElementById("toggle-create-empire")?.addEventListener("click", () => {
    const panel = document.getElementById("create-empire-panel");
    panel.hidden = !panel.hidden;
  });
  document.getElementById("create-empire-form")?.addEventListener("submit", async (event) => {
    event.preventDefault();
    const stateNode = document.getElementById("create-empire-state");
    const id = Number(document.getElementById("new-empire-id").value);
    if (!Number.isSafeInteger(id) || id < 0) {
      stateNode.textContent = "country_id 必须是非负整数。";
      return;
    }
    stateNode.textContent = "正在建立…";
    try {
      await context.api.createEmpire({
        country_id: id,
        name: document.getElementById("new-empire-name").value.trim(),
        enabled: document.getElementById("new-empire-enabled").checked,
      });
      const next = asArray(await context.api.listEmpires(), ["empires"]);
      context.setEmpires(next);
      context.selectEmpire(id);
      context.toast("帝国映射已建立");
      await showEmpires(container, context, isCurrent);
    } catch (error) {
      stateNode.textContent = `建立失败：${error.message}`;
    }
  });
  document.querySelectorAll("[data-empire-id]").forEach((button) => {
    button.addEventListener("click", async () => {
      context.selectEmpire(button.dataset.empireId);
      await showEmpires(container, context, isCurrent);
    });
  });
  document.querySelectorAll("[data-tab]").forEach((button) => {
    button.addEventListener("click", async () => {
      activeTab = button.dataset.tab;
      await showEmpires(container, context, isCurrent);
    });
  });
  if (empire) {
    const host = document.getElementById("empire-tab-content");
    await loadActiveTab(host, empire, context, isCurrent);
  }
}
