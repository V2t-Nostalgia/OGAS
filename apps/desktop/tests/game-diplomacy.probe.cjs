"use strict";

const assert = require("node:assert/strict");
const { execFileSync } = require("node:child_process");
const fs = require("node:fs");
const path = require("node:path");
const { _electron: electron } = require("playwright-core");
const { makeFixture, makeSelectorFixture } = require("./fixtures/game-diplomacy.cjs");

const desktop = path.resolve(__dirname, "..");
const project = path.resolve(desktop, "../..");
const [output, scratch, locale = "zh-CN", greyFixture] = process.argv.slice(2);
assert.ok(output && scratch, "Supply an evidence directory and a private scratch directory");
assert.ok(["en", "zh-CN"].includes(locale), "Use a supported Bridge language");
const out = path.resolve(output);
const temporary = path.resolve(scratch);
const reference = (name) => path.join(temporary, name);
const PATH = "/api/platform/bridge/game-diplomacy";

async function main() {
  fs.mkdirSync(out, { recursive: true });
  fs.mkdirSync(temporary);
  const saves = reference("saves"), world = reference("world");
  for (const dir of ["game", "steam", "user", "runtime", "ProgramFiles", "ProgramFiles(x86)", "AppData", "LocalAppData"])
    fs.mkdirSync(path.join(world, dir), { recursive: true });
  fs.writeFileSync(path.join(world, "game/launcher-settings.json"),
    JSON.stringify({ version: "Synthetic Fixture v4.5.4", rawVersion: "v4.5.4", distPlatform: "synthetic" }));
  const env = {
    ...process.env, USERPROFILE: temporary, APPDATA: path.join(world, "AppData"),
    LOCALAPPDATA: path.join(world, "LocalAppData"), ProgramFiles: path.join(world, "ProgramFiles"),
    "ProgramFiles(x86)": path.join(world, "ProgramFiles(x86)"), OGAS_PYTHON: "python", OGAS_SAVE_ROOTS: saves,
    PYTHONDONTWRITEBYTECODE: "1",
    PYTHONUSERBASE: execFileSync("python", ["-B", "-c", "import site; print(site.getuserbase())"],
      { encoding: "utf8", windowsHide: true }).trim(),
  };
  for (const key of ["ELECTRON_RUN_AS_NODE", "OGAS_DESKTOP_TEST_MODE", "OGAS_DESKTOP_TEST_BACKEND",
    "OGAS_DESKTOP_USER_DATA", "OGAS_DESKTOP_SETTINGS_PATH", "OGAS_DESKTOP_OVERLAY", "OGAS_DESKTOP_HEADLESS"]) delete env[key];
  const python = { cwd: project, encoding: "utf8", windowsHide: true,
    env: { ...env, PYTHONPATH: [project, path.join(project, "src"), path.join(project, "modules/galaxy_meeting")].join(path.delimiter) } };
  execFileSync("python", [path.join(desktop, "tools/make_fixture_save.py"), saves, "--war"], python);
  execFileSync("python", [path.join(desktop, "tests/fixtures/seed_bridge_state.py"), reference("platform-data"), saves, world], python);
  fs.writeFileSync(reference("bridge-preferences.json"),
    JSON.stringify({ locale, cinematic: { skip: true }, overlay: { enabled: false } }));
  const app = await electron.launch({ executablePath: require("electron"), cwd: desktop,
    args: [desktop, `--user-data-dir=${temporary}`], env, timeout: 60000 });
  const errors = [];
  try {
    const page = await app.firstWindow();
    page.setDefaultTimeout(45000);
    page.on("pageerror", error => errors.push(error.message));
    await page.waitForFunction(async () => (await window.ogasDesktop?.backend.state())?.phase === "ready", null, { timeout: 120000 });
    await page.locator("button.term-opt").filter({ hasText: "Synthetic Fixture Concord" }).first().click();
    await page.locator("button.term-opt").filter({ hasText: "Synthetic Fixture Concord  #0" }).click();
    await page.waitForFunction(() => !document.querySelector(".term"));
    const entry = page.locator('[data-page="game-diplomacy"]');
    const panel = page.locator("#page-game-diplomacy");
    const action = panel.locator('[data-operation="research_agreement"]');
    const quote = panel.locator("#gdip-quote-button");
    const shot = name => page.screenshot({ path: path.join(out, name + ".png"), animations: "disabled" });
    await entry.click();
    await action.click();
    const readOnly = await panel.locator(".gdip-status").first().innerText();
    assert.match(readOnly, locale === "en" ? /Observing · writes unavailable/i : /观察中 · 暂不可写入/);
    assert.ok(await quote.isDisabled());
    await shot("00-real-backend-unavailable");
    await page.locator('[data-page="overview"]').click();
    await app.evaluate(({ ipcMain }, { data, url, locale }) => {
      const original = ipcMain._invokeHandlers.get("backend:request");
      const fixture = global.diploFixture = { data, calls: [], polls: 0, chatCalls: [], messages: [], jobs: [], rulesStage: "ready" };
      fixture.data.actions[0].inputs[0].options = [7, 9, 10].map(value => ({ value, label: `Fixture empire ${value}` }));
      ipcMain.removeHandler("backend:request");
      ipcMain.handle("backend:request", async (event, request) => {
        if (request.path.split("?")[0] === url) {
          fixture.polls++;
          fixture.locale = new URLSearchParams(request.path.split("?")[1]).get("locale");
          return fixture.error ? { ok: false, error: fixture.error } : { ok: true, data: structuredClone(fixture.data) };
        }
        if (request.path === url + "/quote") {
          fixture.calls.push({ type: "quote", ...request.body });
          if (fixture.definitionUnavailable) {
            return { ok: true, data: { rejected: [{ detail: "definition_table_unqualified:CTechnology" }] } };
          }
          if (fixture.data.candidate_fixture) {
            return { ok: true, data: { instances: [{ instance_id: `fixture-offer-${fixture.calls.length}`,
              parameters: request.body.target }] } };
          }
          return { ok: true, data: { instances: [{ instance_id: `fixture-offer-${fixture.calls.length}`,
            parameters: request.body.target, parameter_sources: { diplomatic_quote: {
              acceptance: { status: "current_engine", total: 0, factors: ["Base: -30", "Opinion: +30"] },
            } } }] } };
        }
        if (request.path === url + "/submit") {
          fixture.calls.push({ type: "submit", ...request.body });
          return { ok: true, data: { receipt: { request_id: request.body.request_id,
            operation_id: request.body.operation_id, status: "confirmed", save_date: "2203.01.01" } } };
        }
        if (fixture.chat && request.path === "/api/platform/empires/0/chat") {
          if (request.method === "POST") {
            fixture.chatCalls.push(request.body);
            const { role, message, client_message_id } = request.body;
            const id = fixture.messages.length + 1;
            const job_id = `t360-chat-${id}`;
            const created_at = new Date().toISOString();
            const user = { id, job_id, role, speaker: "user", text: message, client_message_id, created_at };
            const job = { job_id, kind: "chat", country_id: 0, role, user_message_id: id, state: "running", created_at };
            const text = locale === "en"
              ? "This review submitted no changes. Rules were still being prepared for this turn. Send the assignment again once the rules are ready."
              : "本轮没有提交变更。规则资料仍在准备。规则就绪后，请重新发送委派。";
            const reply = { id: id + 1, role, speaker: "assistant", text, created_at, job_id, reply_to: id };
            fixture.messages.push(user);
            fixture.jobs.push({ ...job, state: "completed", finished_at: created_at, reply_message: reply,
              reply_message_id: reply.id, result: { rules_context: { stage: "scanning" }, role_responses: [{ role, message: text }] } });
            fixture.rulesStage = "scanning";
            return { ok: true, data: { job, user_message: user, messages: [...fixture.messages] } };
          }
          return { ok: true, data: { messages: [...fixture.messages], jobs: [...fixture.jobs] } };
        }
        if (fixture.chat && request.path.startsWith("/api/platform/jobs/t360-chat-")) {
          const job = fixture.jobs.find(row => row.job_id === request.path.split("/").at(-1));
          if (!fixture.messages.includes(job.reply_message)) fixture.messages.push(job.reply_message);
          return { ok: true, data: { job } };
        }
        const result = await original(event, request);
        if (!result?.ok || request.method !== "GET") return result;
        if (request.path === "/api/platform/status" && (fixture.chat || fixture.definitionSelfcheck)) {
          return { ...result, data: { ...result.data, rules_index: { stage: fixture.rulesStage },
            session: { ...result.data.session, read_only_planning: true,
              definition_selfcheck: fixture.definitionSelfcheck } } };
        }
        if (fixture.chat && request.path === "/api/platform/empire_selection") {
          return { ...result, data: { ...result.data, manage_player: true } };
        }
        if (fixture.chat && request.path === "/api/platform/empires/0/health") {
          return { ...result, data: { ...result.data, config_setup_errors: [], roles: { military: { configured: true } } } };
        }
        return result;
      });
    }, { data: makeFixture("t346-ui", locale), url: PATH, locale });

    await entry.click();
    const input = panel.locator("#gdip-input-target_country_id");
    const submit = panel.locator("#gdip-submit-button");
    await action.click();
    await input.selectOption("7");
    assert.ok(await quote.isEnabled());
    await shot("01-target-7");
    await input.evaluate(node => { window.t346Input = node; });
    await action.click();
    assert.equal(await input.inputValue(), "");
    assert.ok(await input.evaluate(node => node === window.t346Input));
    assert.ok(await quote.isDisabled());
    await shot("02-reselected-empty");
    await input.selectOption("9");
    await quote.click();
    await panel.locator('[data-quote-state="instance"]').waitFor();
    assert.match(await panel.locator(".gdip-quote").innerText(), /0[\s\S]*Base: -30[\s\S]*Opinion: \+30/);
    await shot("03-requoted-9");

    await input.evaluate(node => {
      node.focus();
      const changes = window.t346Changes = { added: 0, removed: 0 };
      const viewport = node.closest(".viewport");
      viewport.scrollTop = 24;
      window.t346Scroll = viewport.scrollTop;
      const observer = new MutationObserver(records => {
        for (const record of records) {
          changes.added += [...record.addedNodes].filter(node => node.nodeType === 1).length;
          changes.removed += [...record.removedNodes].filter(node => node.nodeType === 1).length;
        }
      });
      observer.observe(document.getElementById("page-game-diplomacy"), { childList: true, subtree: true });
      window.t346Observer = observer;
    });
    const polls = await app.evaluate(() => global.diploFixture.polls);
    const pollDeadline = Date.now() + 15000;
    while (await app.evaluate(() => global.diploFixture.polls) < polls + 2) {
      assert.ok(Date.now() < pollDeadline, "two diplomacy polls did not finish");
      await page.waitForTimeout(250);
    }
    const stable = await input.evaluate(node => {
      window.t346Observer.disconnect();
      return { ...window.t346Changes, sameNode: node === window.t346Input, focused: node === document.activeElement,
        scrollPreserved: node.closest(".viewport").scrollTop === window.t346Scroll };
    });
    assert.deepEqual(stable, { added: 0, removed: 0, sameNode: true, focused: true, scrollPreserved: true });

    await input.evaluate(node => { node.value = "10"; });
    await submit.click();
    await submit.locator("xpath=self::*[@disabled]").waitFor();
    const callsAfterStale = await app.evaluate(() => structuredClone(global.diploFixture.calls));
    assert.deepEqual(callsAfterStale.map(row => [row.type, row.target?.target_country_id]), [["quote", 9]]);
    await quote.click();
    await submit.click();
    await panel.getByText("2203.01.01", { exact: false }).last().waitFor();
    const calls = await app.evaluate(() => structuredClone(global.diploFixture.calls));
    assert.deepEqual(calls.map(row => [row.type, row.target?.target_country_id ?? row.instance_id]),
      [["quote", 9], ["quote", 10], ["submit", "fixture-offer-2"]]);
    await app.evaluate(() => { global.diploFixture.data.actions[0].authorization = "off"; });
    await quote.locator("xpath=self::*[@disabled]").waitFor();
    assert.equal(await input.inputValue(), "10");
    assert.ok(await input.evaluate(node => node === window.t346Input));
    await shot("04-revoked-current-input");

    const commercial = panel.locator('[data-operation="commercial_pact"]');
    await commercial.click();
    const choice = panel.locator("select#gdip-input-target_country_id");
    await choice.selectOption("8");
    assert.ok(await quote.isEnabled());
    await commercial.click();
    assert.equal(await choice.inputValue(), "");
    assert.ok(await quote.isDisabled());
    await choice.selectOption("8");
    await quote.click();
    await panel.locator('[data-quote-state="instance"]').waitFor();
    const last = await app.evaluate(() => global.diploFixture.calls.at(-1));
    assert.equal(last.operation_id, "commercial_pact");
    assert.equal(last.target.target_country_id, 8);
    await shot("05-requoted-country-choice");

    for (const id of ["respond/13510798882111488/accept", "respond/13510798882111488/reject",
      "federation-vote/327/oppose", "community-vote/2/support", "event/17/0"]) {
      const button = panel.locator(`[data-operation="${id}"]`);
      assert.ok(await button.evaluate(el => el.classList.contains("btn")));
      assert.equal(await button.evaluate(el => el.classList.contains("danger")), /reject|oppose/.test(id));
      await button.click();
      await button.locator('xpath=self::*[@aria-pressed="true"]').waitFor();
    }
    await shot("07-inbox-buttons");
    await commercial.click();
    await choice.selectOption("8");
    await app.evaluate(() => { global.diploFixture.definitionUnavailable = true; });
    await quote.click();
    const def = panel.locator('[data-quote-state="unavailable"]');
    await def.waitFor();
    assert.match(await def.innerText(), locale === "en" ? /Required data: technologies/ : /所需资料为科技定义/);
    assert.doesNotMatch(await def.innerText(), /definition_table_unqualified/);
    assert.ok(await submit.isHidden());
    await shot("08-definition-unavailable");

    await app.evaluate(() => {
      const { data } = global.diploFixture;
      data.write_allowed = false;
      data.reason = "game_not_paused";
    });
    await panel.getByText(locale === "en" ? /Pause Stellaris to request/ : /暂停群星后即可请求/).waitFor();
    assert.ok(await quote.isDisabled() && await submit.isDisabled());
    assert.equal(await choice.inputValue(), "8");
    await shot("06-paused-window-required");

    await app.evaluate(() => {
      const action = global.diploFixture.data.actions.find(entry => entry.id === "commercial_pact");
      action.inputs = [{ name: "target_country_id", type: "integer" }];
      global.diploFixture.data.write_allowed = true;
    });
    await panel.getByText(locale === "en" ? /No empire is available for this action/ : /当前没有可选的对象帝国/).waitFor();
    assert.ok(await choice.isDisabled() && await quote.isDisabled());
    assert.equal(await panel.locator("input#gdip-input-target_country_id").count(), 0);
    assert.equal(await app.evaluate(() => global.diploFixture.calls.filter(row => row.type === "submit").length), 1);
    await shot("09-no-country-candidates");

    await app.evaluate((_, data) => {
      const fixture = global.diploFixture;
      fixture.data = data;
      fixture.definitionUnavailable = false;
      const create = fixture.data.actions.find(entry => entry.id === "create_federation");
      create.inputs[0].options[1].reason_text = "Original engine text from the test fixture";
    }, makeSelectorFixture(locale));
    const zh = locale === "zh-CN";
    const operation = id => panel.locator(`[data-operation="${id}"]`);
    const create = operation("create_federation");
    await create.waitFor();
    await create.click();
    assert.equal(await app.evaluate(() => global.diploFixture.locale), locale);
    const recipient = panel.locator("#gdip-input-recipient_country_id");
    assert.ok(await recipient.locator('option[value="2"]').evaluate(option => option.disabled));
    assert.ok(await quote.isDisabled());
    assert.match(await panel.locator(".gdip-unavailable-options").innerText(), zh ? /该帝国已加入联邦/ : /already in a federation/);
    assert.doesNotMatch(await panel.locator(".gdip-unavailable-options").innerText(), /Original engine text/);
    const inbox = panel.locator(".gdip-inbox-item");
    assert.ok((await inbox.allInnerTexts()).some(value => value.includes(zh ? "设立使馆的请求" : "Embassy request")));
    assert.ok((await inbox.allInnerTexts()).some(value => value.includes(zh ? "顾问的建议" : "An advisor's recommendation")));
    await shot("14-federation-create");

    // Exercise outer page scrolling and the inner roster independently.
    await panel.evaluate(node => { node.scrollTop = 0; });
    const roster = panel.locator(".gdip-roster-list");
    const scrollBefore = await roster.evaluate(node => {
      node.scrollTop = 0;
      return { height: node.clientHeight, scrollHeight: node.scrollHeight };
    });
    assert.ok(scrollBefore.scrollHeight > scrollBefore.height, "Roster fixture needs a scrollable list");
    await roster.hover();
    await page.mouse.wheel(0, 100);
    await page.waitForFunction(() => document.querySelector(".gdip-roster-list")?.scrollTop > 0);
    const geometry = await roster.evaluate(node => {
      const body = node.getBoundingClientRect();
      const panel = node.closest(".gdip-roster").getBoundingClientRect();
      const title = node.previousElementSibling.querySelector("h2").getBoundingClientRect();
      const group = node.querySelector(".gdip-group").getBoundingClientRect();
      return { scrollTop: node.scrollTop, titleVisible: title.top >= panel.top && title.bottom <= body.top,
        groupVisible: group.top >= body.top - 1 && group.bottom <= body.bottom,
        groupBackground: getComputedStyle(node.querySelector(".gdip-group")).backgroundColor,
        pageScroll: node.closest(".gdip-page").scrollTop };
    });
    assert.ok(geometry.titleVisible && geometry.groupVisible, JSON.stringify(geometry));
    assert.match(geometry.groupBackground, /^rgb\(/);
    assert.equal(geometry.pageScroll, 0);
    await shot("15-roster-scroll");

    await app.evaluate(() => {
      const rows = global.diploFixture.data.actions.filter(entry => entry.candidate_source);
      for (const row of rows) Object.assign(row, { authorization: "granted", qualification: "edition" });
    });
    await recipient.selectOption("1");
    await quote.click();
    await panel.locator('[data-quote-state="instance"]').waitFor();
    assert.ok(await submit.isEnabled());
    await operation("join_federation/8").click();
    assert.ok(await submit.isHidden());
    await recipient.selectOption("2");
    await quote.click();
    await panel.locator('[data-quote-state="instance"]').waitFor();
    const federated = await app.evaluate(() => global.diploFixture.calls.at(-1));
    assert.deepEqual(federated.target, { federation_id: 8, recipient_country_id: 2 });
    await shot("16-federation-join");
    await operation("propose_galactic_resolution").click();
    const definition = panel.locator("#gdip-input-definition");
    const definitionKey = "resolution_greatergood_workers_rights";
    await definition.selectOption(definitionKey);
    assert.match(await definition.innerText(), zh ? /工人权利/ : /Workers' Rights/);
    assert.doesNotMatch(await definition.innerText(), /resolution_greatergood/);
    await quote.click();
    await panel.locator('[data-quote-state="instance"]').waitFor();
    const resolution = await app.evaluate(() => global.diploFixture.calls.at(-1));
    assert.deepEqual(resolution.target, { target: null, definition: definitionKey });
    const quoteTitleVisible = await quote.evaluate(button => {
      const console = button.closest(".console");
      const head = console.querySelector(".console-head h2").getBoundingClientRect();
      return head.top >= console.getBoundingClientRect().top;
    });
    assert.ok(quoteTitleVisible);
    await shot("17-community-resolution");
    await app.evaluate(() => {
      const row = global.diploFixture.data.actions.find(entry => entry.id === "propose_galactic_resolution");
      row.candidate_source.snapshot_id = "same-date-different-save";
      row.inputs[0].options = [];
      row.reason_code = "resolution_rules_unavailable";
      row.candidate_available = false;
    });
    await panel.getByText(zh ? /决议规则资料暂不可用/ : /Resolution rules are unavailable/).waitFor();
    assert.ok(await quote.isDisabled() && await submit.isHidden());
    await shot("18-community-empty");

    if (greyFixture) {
      await app.evaluate((_electron, data) => {
        global.diploFixture.data = { ...data, write_allowed: true, reason: null };
        const live = global.diploFixture.data.actions.find(row => row.id === "event/5/1");
        live.authorization = "granted";
      }, JSON.parse(fs.readFileSync(greyFixture, "utf8")));
      const grey = operation("event/5/0");
      await grey.waitFor();
      assert.ok(await grey.isDisabled());
      assert.match(await grey.locator("..").locator(".gdip-event-reason").innerText(), /Alloys stockpile/);
      const live = operation("event/5/1");
      await live.click();
      await quote.click();
      await submit.waitFor();
      const count = await app.evaluate(() => global.diploFixture.calls.length);
      await app.evaluate(() => {
        Object.assign(global.diploFixture.data.actions.find(row => row.id === "event/5/1"), {
          candidate_available: false, reason_code: "player_event_option_not_allowed_by_game",
        });
      });
      await submit.waitFor({ state: "hidden" });
      assert.ok(await quote.isDisabled() && await live.isDisabled());
      assert.equal(await app.evaluate(() => global.diploFixture.calls.length), count);
      await grey.scrollIntoViewIfNeeded();
      await shot("19-grey-event");
    }

    await app.evaluate(() => { global.diploFixture.definitionSelfcheck = { state: "pending", tables: [] }; });
    await page.evaluate(() => { location.hash = "#/settings/launch"; });
    const refreshStatus = () => page.evaluate(() => window.__ogasBridge.data.refresh("status"));
    const revealStatus = text => page.waitForFunction(needle => {
      const row = [...document.querySelectorAll(".notice-line")].find(node => node.textContent.includes(needle));
      if (!row) return false;
      row.scrollIntoView({ block: "center" });
      return true;
    }, text);
    await refreshStatus();
    await revealStatus(locale === "en" ? "Checking which game data" : "正在检查游戏资料");
    await shot("10-definition-check-pending");
    await app.evaluate(() => { global.diploFixture.definitionSelfcheck = { state: "complete", tables: [
      { table: "CTechnology", qualified: false, reason: "element_unreadable" },
      { table: "CBuildingType", qualified: true },
    ] }; });
    await refreshStatus();
    await page.getByText(locale === "en" ? /Required data: technologies/ : /所需资料为科技定义/).waitFor();
    await revealStatus(locale === "en" ? "Game data check complete" : "游戏资料自检结束");
    await shot("11-definition-check-complete");

    await app.evaluate(() => { global.diploFixture.chat = true; });
    await page.evaluate(() => { location.hash = "#/command/military"; });
    await page.evaluate(async () => {
      await Promise.all(["status", "selection", "health"].map(key => window.__ogasBridge.data.refresh(key)));
    });
    const command = page.locator("#page-command");
    const composer = command.locator(".composer textarea");
    const send = command.locator(".composer .bar button");
    await composer.fill(locale === "en" ? "Assess the fleet and wait." : "评估舰队并等待。");
    await send.click();
    const completed = command.locator(".job-card.done");
    await completed.getByText(locale === "en" ? /This review ran without rule data/ : /审议时规则资料尚不可用/).waitFor();
    await command.locator(".messages").getByText(locale === "en" ? /Send the assignment again/ : /请重新发送委派/).waitFor();
    assert.equal(await command.locator(".job-card.running").count(), 0);
    await refreshStatus();
    await shot("12-delegate-while-rules-prepare");
    await app.evaluate(() => { global.diploFixture.rulesStage = "ready"; });
    await refreshStatus();
    await composer.fill(locale === "en" ? "Review the fleet again." : "重新评估舰队。");
    assert.ok(await send.isEnabled());
    const chatCalls = await app.evaluate(() => global.diploFixture.chatCalls);
    assert.equal(chatCalls.length, 1);
    assert.equal(chatCalls[0].role, "military");
    await shot("13-rules-ready-no-replay");
    assert.deepEqual(errors, []);
    fs.writeFileSync(path.join(out, "report.json"), JSON.stringify({
      electron: await app.evaluate(() => process.versions.electron), polls: 2, stable, calls,
      staleSubmitCalls: 0, reselectedEmpty: true, disabledAfterRevocation: true, choiceQuote: last, errors,
      locale, readOnly, pauseReasonVisible: true, chatCalls: chatCalls.length, automaticReplay: 0,
      selectors: { geometry, federated, resolution, staleConfirmVisible: false },
      fixture: "isolated synthetic save for real backend GET, then captured diplomacy, Native self-check and chat projections; no game",
    }, null, 2) + "\n");
  } catch (error) {
    const page = await app.firstWindow();
    await page.screenshot({ path: path.join(out, "failure.png"), animations: "disabled", timeout: 5000 }).catch(() => {});
    const state = await app.evaluate(() => ({ chatCalls: global.diploFixture?.chatCalls, jobs: global.diploFixture?.jobs }));
    fs.writeFileSync(path.join(out, "failure.json"), JSON.stringify({ error: String(error), errors, state }, null, 2));
    throw error;
  } finally {
    await app.close();
  }
}

main().catch(error => { console.error(error); process.exitCode = 1; });
