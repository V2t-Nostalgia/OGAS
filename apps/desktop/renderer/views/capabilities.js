import { asArray, emptyState, errorState, html, mount, prettyJson, textValue } from "../lib/dom.js";

export async function showCapabilities(container, context, isCurrent) {
  let payload;
  let error;
  try {
    payload = await context.api.getCapabilities();
  } catch (caught) {
    error = caught;
  }
  if (!isCurrent()) return;
  const tools = asArray(payload, ["tools", "capabilities"]);
  const session = payload?.session && typeof payload.session === "object" ? payload.session : {};
  mount(container, html`
    <div class="view-heading"><div><p class="eyebrow">CAPABILITY REGISTRY</p><h2>可用能力</h2><p>工具目录来自当前会话的实际注册表。搜索只筛选已返回的真实工具。</p></div><span class="status-tag">${tools.length} tools</span></div>
    ${error ? errorState(error) : ""}
    <section class="panel">
      <div class="capability-toolbar"><input id="capability-search" placeholder="按工具名、说明或来源筛选" autocomplete="off"><span class="status-tag good">${textValue(session.session_id || session.name, "current session")}</span></div>
      <div id="capability-list">${tools.length ? html`<div class="capability-grid">${tools.map((tool) => {
        const name = tool.name || tool.tool || tool.id || "unnamed";
        const description = tool.description || tool.summary || tool.title || "";
        const search = `${name} ${description} ${tool.source || ""} ${tool.category || ""}`.toLowerCase();
        return html`<article class="capability-card" data-search="${search}"><strong>${name}</strong><small>${description || "后端未提供说明"}</small><div class="chip-row" style="margin-top:8px"><span class="chip">${tool.kind || tool.category || "tool"}</span>${tool.source ? html`<span class="chip">${tool.source}</span>` : ""}${tool.verified === true ? html`<span class="chip on">verified</span>` : ""}</div>${tool.parameters || tool.input_schema ? html`<details class="details-block"><summary>参数结构</summary><pre>${prettyJson(tool.parameters || tool.input_schema)}</pre></details>` : ""}</article>`;
      })}</div>` : emptyState("能力目录为空", "后端当前没有注册任何工具，未生成示意条目。")}</div>
    </section>
    <section class="panel" style="margin-top:14px"><div class="panel-heading"><div><p class="kicker">SESSION SCOPE</p><h3>会话与授权上下文</h3></div></div><dl class="kv-list"><div><dt>Session</dt><dd>${textValue(session.session_id)}</dd></div><div><dt>Game date</dt><dd>${textValue(session.game_date)}</dd></div><div><dt>Mode</dt><dd>${textValue(session.mode)}</dd></div></dl><details class="details-block"><summary>查看原始响应</summary><pre>${prettyJson(payload)}</pre></details></section>`);

  const search = document.getElementById("capability-search");
  search?.addEventListener("input", () => {
    const needle = search.value.trim().toLowerCase();
    document.querySelectorAll("[data-search]").forEach((node) => {
      node.hidden = Boolean(needle) && !node.dataset.search.includes(needle);
    });
  });
}
