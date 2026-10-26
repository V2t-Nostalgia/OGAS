import { asArray, emptyState, errorState, html, mount, prettyJson, textValue } from "../lib/dom.js";

function renderRule(rule) {
  if (typeof rule === "string") return html`<article class="result-card"><p>${rule}</p></article>`;
  const title = rule.name || rule.title || rule.id || rule.key || "规则条目";
  const description = rule.description || rule.summary || rule.text || rule.snippet || rule.value || "";
  const rawSource = rule.source || rule.source_file || rule.path || rule.mod || "";
  const source = rawSource && typeof rawSource === "object"
    ? `${rawSource.layer_name || ""} · ${rawSource.relative_path || rawSource.absolute_path || ""}${rawSource.line ? ":" + rawSource.line : ""}`
    : rawSource;
  const kind = rule.kind || rule.family || "";
  return html`<article class="result-card"><h4>${title}</h4><p>${description}</p><div class="chip-row">${kind ? html`<span class="chip">${kind}</span>` : ""}${rule.verified === true ? html`<span class="chip on">verified</span>` : ""}</div>${source ? html`<div class="source">${source}</div>` : ""}<details class="details-block"><summary>结构化记录</summary><pre>${prettyJson(rule)}</pre></details></article>`;
}

export async function showRules(container, context, isCurrent) {
  mount(container, html`
    <div class="view-heading"><div><p class="eyebrow">RULES / CLAUSEWITZ QUERY</p><h2>规则查询</h2><p>查询游戏与 Mod 的静态规则。结果会保留实际来源文件，便于核对。</p></div><span class="status-tag">本地规则库 · 只读</span></div>
    <div class="grid-main-side">
      <section class="panel">
        <div class="panel-heading"><div><p class="kicker">QUERY</p><h3>检索条件</h3></div></div>
        <form id="rules-form">
          <label>检索词或自然语言描述<textarea id="rules-query" required placeholder="优先输入定义 ID 或英文关键词，例如 tech_lasers_1、ship_size、fallen_empire"></textarea></label>
          <div class="three-fields">
            <label>类型<input id="rules-kind" placeholder="technology / ship / event / …" autocomplete="off"></label>
            <label>实体 ID<input id="rules-key" placeholder="可选精确键" autocomplete="off"></label>
            <label>返回上限<input id="rules-limit" type="number" min="1" max="200" value="25"></label>
          </div>
          <div class="button-row"><button type="submit" id="rules-submit" class="primary">执行查询</button><span class="hint">精确键和英文关键词最可靠；当前中文语义召回可能返回空结果。</span></div>
        </form>
        <div id="rules-results" style="margin-top:16px"></div>
      </section>
      <aside class="panel">
        <div class="panel-heading"><div><p class="kicker">EVIDENCE POLICY</p><h3>结果约束</h3></div></div>
        <p class="hint">静态解析只证明规则文本和可达结构；运行时能力仍需 Capability Registry 与执行后核验。跨 Mod 动态变量会保留条件，不伪造确定性结论。</p>
        <dl class="kv-list"><div><dt>访问范围</dt><dd>本机只读</dd></div><div><dt>结果形式</dt><dd>可审计的结构化记录</dd></div><div><dt>来源</dt><dd>游戏与 Mod 定义文件</dd></div></dl>
      </aside>
    </div>`);

  const form = document.getElementById("rules-form");
  const submit = document.getElementById("rules-submit");
  const results = document.getElementById("rules-results");
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const query = document.getElementById("rules-query").value.trim();
    if (!query) return;
    const body = { query, limit: Number(document.getElementById("rules-limit").value || 25) };
    const kind = document.getElementById("rules-kind").value.trim();
    const key = document.getElementById("rules-key").value.trim();
    if (kind) body.kind = kind;
    if (key) body.key = key;
    submit.disabled = true;
    const started = Date.now();
    let timer = null;
    const updateLoading = () => {
      if (!isCurrent()) {
        if (timer) clearInterval(timer);
        return;
      }
      const elapsed = Math.round((Date.now() - started) / 1000);
      submit.textContent = `查询中 · ${elapsed}s`;
      results.innerHTML = `<div class="view-loading"><span class="spinner"></span>正在检索规则证据 · ${elapsed}s${elapsed < 5 ? "" : "。首次建立规则索引可能需要数分钟，查询仍在继续。"}</div>`;
    };
    updateLoading();
    timer = setInterval(updateLoading, 1000);
    try {
      const payload = await context.api.queryRules(body);
      if (!isCurrent()) return;
      const items = asArray(payload, ["results", "matches", "items", "records"]);
      mount(results, items.length
        ? html`<div class="result-list">${items.map(renderRule)}</div><details class="details-block"><summary>完整响应</summary><pre>${prettyJson(payload)}</pre></details>`
        : html`${emptyState("没有匹配结果", "请优先尝试定义 ID、英文关键词或更精确的实体类型。当前中文自然语言检索可能无法匹配。")}<details class="details-block"><summary>完整响应</summary><pre>${prettyJson(payload)}</pre></details>`);
    } catch (error) {
      if (isCurrent()) mount(results, errorState(error));
    } finally {
      clearInterval(timer);
      submit.disabled = false;
      submit.textContent = "执行查询";
    }
  });
}
