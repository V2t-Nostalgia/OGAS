import { html, mount, prettyJson } from "../lib/dom.js";

export async function showDiplomacy(container, context, isCurrent) {
  const country = context.selectedEmpire();
  if (!country) { mount(container, html`<p>请先选择一个帝国。</p>`); return; }
  const countryId = country.country_id ?? country.id;
  const state = await context.api.getDiplomacy(countryId);
  if (!isCurrent()) return;
  const parties = state.identities || [];
  const choices = (all = false) => parties.filter(p => all || String(p.country_id) !== String(countryId)).map(p => html`<option value="${p.country_id}">${p.display_name || p.country_id}</option>`);
  const meetings = state.meetings || [], drafts = state.drafts || [];
  mount(container, html`
    <h2>外交事务 · ${country.name || countryId}</h2>
    <p>身份由当前帝国确定。正式发送前核对内容；各签署方独立批准当前版本。</p>
    <div class="grid-main-side"><div class="stack">
    <section class="panel"><h3>照会与正式文书</h3>
      <form id="diplomacy-note-form">
        <label>接收方（可多选）<select name="recipients" multiple required>${choices()}</select></label>
        <label>范围<select name="visibility"><option value="private">私人</option><option value="public">公开</option></select></label>
        <label>类型<select name="msg_type"><option value="message">消息</option><option value="proposal">正式提案</option><option value="response">正式回复</option><option value="declaration">宣言</option><option value="ultimatum">最后通牒</option></select></label>
        <label>主题<input name="subject" required></label><label>正文<textarea name="content" required></textarea></label>
        <label>关联文书 ID<input name="reply_to"></label>
        <details><summary>结构化正式文书字段</summary><p>提案：proposalType、terms、expiresAfter；回复：decision、reason；宣言：declarationType、parameters；最后通牒：demands、deadline、consequenceSequence。</p><textarea name="payload" rows="5">{}</textarea></details>
        <button type="submit">预览并发送</button>
      </form>
    </section>
    <section class="panel"><h3>发起会议</h3><form id="meeting-request-form">
      <label>参与方<select name="recipients" multiple required>${choices()}</select></label>
      <label>议题<textarea name="content" required></textarea></label>
      <label>级别<select name="urgency"><option value="2">普通</option><option value="1">重要</option><option value="0">紧急</option></select></label>
      <button>预览邀请</button></form>
      ${meetings.map(m => html`<article class="panel"><h4>${m.topic}</h4><p>${m.meeting_status} · ${m.meeting_session_id}</p>
        <button data-meeting="${m.meeting_session_id}" data-operation="accept">接受邀请</button>
        <button data-meeting="${m.meeting_session_id}" data-operation="reject">拒绝邀请</button>
        <button data-meeting="${m.meeting_session_id}" data-operation="meeting_refresh">刷新会议室</button>
        <button data-meeting="${m.meeting_session_id}" data-operation="meeting_complete">完成并归档</button>
        <label>发言额度<input type="number" min="1" value="${m.speech_limit || 20}" data-limit="${m.meeting_session_id}"></label>
        <button data-meeting="${m.meeting_session_id}" data-operation="meeting_speech_limit">更新主席发言额度</button>
      </article>`)}
    </section>
    <section class="panel"><h3>联合草案</h3><form id="draft-form">
      <input name="draft_id" type="hidden">
      <label>标题<input name="title" required></label><label>正文<textarea name="body" required></textarea></label>
      <label>署名方<select name="signatories" multiple required>${choices(true)}</select></label>
      <label>类型<select name="publication_type"><option value="joint_statement">联合声明</option><option value="joint_communique">会议联合公报</option></select></label>
      <label>关联会议<select name="meeting_session_id"><option value="">无</option>${meetings.map(m => html`<option value="${m.meeting_session_id}">${m.topic}</option>`)}</select></label>
      <label>临时双边会议室<select name="private_room_id"><option value="">无</option>${(state.rooms || []).filter(r => r.kind !== "lobby" && r.members?.length === 2).map(r => html`<option value="${r.room_id}">${r.room_id}</option>`)}</select></label>
      <button>保存草案</button><button type="reset">新建</button></form>
      ${drafts.map(d => html`<article class="panel"><h4>${d.title} · v${d.revision}</h4><p>${d.body}</p><p>${d.status} · ${d.document_hash}</p>
        <p>批准：${Object.keys(d.approvals || {}).join(", ")}；拒绝：${(d.rejections || []).join(", ")}</p>
        <button data-draft="${d.draft_id}" data-operation="revise">修订</button>
        <button data-draft="${d.draft_id}" data-operation="joint_draft_approve">批准当前版本</button>
        <button data-draft="${d.draft_id}" data-operation="joint_draft_reject">拒绝</button>
        <button data-draft="${d.draft_id}" data-operation="joint_draft_cancel">撤回签署并取消</button>
        <button data-draft="${d.draft_id}" data-operation="joint_draft_publish">正式发布</button>
      </article>`)}
    </section></div><aside class="stack">
    <section class="panel"><h3>会议室通信</h3><form id="room-form">
      <select name="room_id" required>${(state.rooms || []).map(r => html`<option value="${r.room_id}">${r.kind} · ${r.room_id}</option>`)}</select>
      <textarea name="content" required></textarea><button>发送</button></form><pre>${prettyJson(state.messages || [])}</pre></section>
    <section class="panel"><h3>文书、收据及游戏回传</h3><pre>${prettyJson({notes:state.notes, game_executions:state.game_executions})}</pre></section>
    <section class="panel"><h3>归档</h3>${[...(state.archives || []), ...(state.room_archives || [])].map(a => html`<details><summary>${a.meeting?.topic || a.room?.room_id || "会议归档"}</summary><pre>${prettyJson(a)}</pre></details>`)}</section>
    <section class="panel"><h3>会话管理</h3><form id="diplomacy-settings-form"><textarea name="settings">${prettyJson(state.settings || {})}</textarea><button>更新会议设置</button></form><button id="diplomacy-end">终止外交会话并归档</button></section>
    <p id="diplomacy-error" role="alert"></p></aside></div>
    <dialog id="diplomacy-confirm"><h3>确认外交动作</h3><pre></pre><button data-confirm="yes">确认</button><button data-confirm="no">取消</button></dialog>
  `);
  let pending = false;
  async function send(body) {
    if (pending) return;
    pending = true;
    const fingerprint = JSON.stringify([state.session_id, countryId, body]);
    const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(fingerprint));
    const intentKey = "ogas-diplomacy-intent:" + Array.from(new Uint8Array(digest), b => b.toString(16).padStart(2, "0")).join("");
    const requestId = localStorage.getItem(intentKey) || crypto.randomUUID();
    localStorage.setItem(intentKey, requestId);
    const dialog = container.querySelector("#diplomacy-confirm");
    dialog.querySelector("pre").textContent = JSON.stringify(body, null, 2);
    const confirmed = await new Promise(resolve => {
      dialog.querySelectorAll("[data-confirm]").forEach(b => b.onclick = () => { dialog.close(); resolve(b.dataset.confirm === "yes"); });
      dialog.oncancel = () => resolve(false);
      dialog.showModal();
    });
    try {
      if (!confirmed) return;
      const result = await context.api.updateDiplomacy(countryId, {...body, request_id:requestId});
      if (["uncertain", "pending"].includes(result?.status)) throw new Error("结果待确认，请核对收据；不要创建新的重复请求。");
      localStorage.removeItem(intentKey);
      await showDiplomacy(container, context, isCurrent);
    } catch (error) { container.querySelector("#diplomacy-error").textContent = error.message; }
    finally { pending = false; }
  }
  function form(id, build) { container.querySelector(id).onsubmit = e => { e.preventDefault(); try { send(build(new FormData(e.target))); } catch (error) { container.querySelector("#diplomacy-error").textContent = error.message; } }; }
  form("#diplomacy-note-form", f => { const payload = JSON.parse(f.get("payload") || "{}"); if (f.get("msg_type") === "message") payload.subject = f.get("subject"); return {action:"mail_send", recipients:f.getAll("recipients"), visibility:f.get("visibility"), msg_type:f.get("msg_type"), content:f.get("content"), payload, ...(f.get("reply_to") ? {reply_to:f.get("reply_to")} : {})}; });
  form("#meeting-request-form", f => ({action:"meeting_request", recipients:f.getAll("recipients"), content:f.get("content"), urgency:Number(f.get("urgency"))}));
  form("#room-form", f => ({action:"send_text", room_id:f.get("room_id"), content:f.get("content")}));
  form("#diplomacy-settings-form", f => ({action:"settings_update", settings:JSON.parse(f.get("settings"))}));
  container.querySelector("#diplomacy-end").onclick = () => send({action:"game_session_end"});
  form("#draft-form", f => { const id=f.get("draft_id"), meeting=meetings.find(m => m.meeting_session_id === f.get("meeting_session_id")); return id ? {action:"joint_draft_revise", draft_id:id, title:f.get("title"), body:f.get("body")} : {action:!meeting && f.get("private_room_id") ? "ad_hoc_communique" : "joint_draft_create", title:f.get("title"), body:f.get("body"), signatories:f.getAll("signatories"), publication_type:f.get("publication_type"), meeting_session_id:meeting?.meeting_session_id, room_id:meeting?.room_id || f.get("private_room_id")}; });
  container.querySelectorAll("[data-meeting]").forEach(b => b.onclick = () => send(["accept","reject"].includes(b.dataset.operation) ? {action:"meeting_invite_response", meeting_session_id:b.dataset.meeting, accept:b.dataset.operation === "accept"} : {action:b.dataset.operation, meeting_session_id:b.dataset.meeting, ...(b.dataset.operation === "meeting_speech_limit" ? {limit:Number(container.querySelector(`[data-limit="${b.dataset.meeting}"]`).value)} : {})}));
  container.querySelectorAll("[data-draft]").forEach(b => b.onclick = () => {
    const d = drafts.find(d => d.draft_id === b.dataset.draft);
    if (b.dataset.operation === "revise") { const f=container.querySelector("#draft-form"); for (const key of ["draft_id","title","body"]) f.elements[key].value=d[key]; f.scrollIntoView(); return; }
    send({action:b.dataset.operation, draft_id:d.draft_id, revision:d.revision, document_hash:d.document_hash});
  });
}
