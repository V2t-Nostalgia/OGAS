"use strict";
// Render-stability probe (T-274 / T-275 gate): real Electron window + real platform backend on the
// synthetic fixture save. Chat, read-only readiness and the T324 military forms are scripted in main,
// so the renderer, preload, CSS and polling are the shipped ones. Counts DOM replacement and CSS
// animation starts while nothing visible changes.
//   node tests/render-stability.probe.cjs [label]     (run from apps/desktop)
// Exits 1 when the stability assertions fail; the machine-readable numbers go to
// tests/output/stability-<label>/report.json. Derived from Fable's acceptance probe.
const fs = require("node:fs"), os = require("node:os"), path = require("node:path");
const { execFileSync } = require("node:child_process");
const desktop = path.resolve(__dirname, "..");
const nm = path.join(desktop, "node_modules");
const label = process.argv[2] || "current";
const { _electron: electron } = require(path.join(nm, "playwright-core"));
const out = path.join(__dirname, "output", `stability-${label}`); fs.mkdirSync(out, { recursive: true });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

(async () => {
  const temporary = fs.mkdtempSync(path.join(os.tmpdir(), "ogas-fable-probe-"));
  const python = "python", saves = path.join(temporary, "saves"), project = path.resolve(desktop, "../..");
  execFileSync(python, [path.join(desktop, "tools/make_fixture_save.py"), saves, "--war"], { encoding: "utf8" });
  const world = path.join(temporary, "world");
  for (const dir of ["game", "steam", "user", "runtime", "ProgramFiles", "ProgramFiles(x86)"]) fs.mkdirSync(path.join(world, dir), { recursive: true });
  fs.writeFileSync(path.join(world, "game", "launcher-settings.json"), JSON.stringify({ version: "Synthetic Fixture v4.5.4", rawVersion: "v4.5.4", distPlatform: "synthetic" }));
  const isolated = { HOME: temporary, USERPROFILE: temporary, ProgramFiles: path.join(world, "ProgramFiles"), "ProgramFiles(x86)": path.join(world, "ProgramFiles(x86)") };
  execFileSync(python, [path.join(desktop, "tests/fixtures/seed_bridge_state.py"), path.join(temporary, "platform-data"), saves, world], {
    cwd: project, encoding: "utf8", env: { ...process.env, ...isolated, PYTHONPATH: [project, path.join(project, "src"), path.join(project, "modules/galaxy_meeting")].join(path.delimiter) } });
  fs.writeFileSync(path.join(temporary, "bridge-preferences.json"), JSON.stringify({ locale: "zh-CN", cinematic: { skip: true }, overlay: { enabled: false } }));
  const env = { ...process.env, OGAS_PYTHON: python, OGAS_SAVE_ROOTS: saves, ...isolated };
  for (const key of ["ELECTRON_RUN_AS_NODE", "OGAS_DESKTOP_TEST_MODE", "OGAS_DESKTOP_TEST_BACKEND", "OGAS_DESKTOP_USER_DATA", "OGAS_DESKTOP_SETTINGS_PATH", "OGAS_DESKTOP_OVERLAY", "OGAS_DESKTOP_HEADLESS"]) delete env[key];
  const app = await electron.launch({ executablePath: path.join(nm, "electron/dist/electron.exe"), cwd: desktop, args: [desktop, `--user-data-dir=${temporary}`], env, timeout: 90000 });
  const report = { label, desktop, errors: [], pages: {}, chat: {} };
  try {
    const page = await app.firstWindow();
    page.setDefaultTimeout(90000);
    page.on("pageerror", (e) => report.errors.push(e.message));
    const deadline = Date.now() + 180000;
    for (let phase; (phase = await page.evaluate(async () => (await window.ogasDesktop?.backend.state())?.phase)) !== "ready";) {
      if (Date.now() > deadline) throw new Error(`backend not ready (${phase})`);
      await sleep(250);
    }
    await page.locator("button.term-opt").filter({ hasText: "Synthetic Fixture Concord" }).first().click();
    await page.locator("button.term-opt").filter({ hasText: "Synthetic Fixture Concord  #0" }).click();
    await page.waitForSelector("#app .rail");
    await page.waitForFunction(() => !document.querySelector(".term"), null, { timeout: 180000 });
    report.versions = await app.evaluate(() => process.versions.electron);

    // Script chat and its read-only readiness in main; the real backend never receives a chat or Native write.
    // Reproduce a late first GET with OGAS_PROBE_DELAY="military/=20000,modules=15000".
    const delays = Object.fromEntries((process.env.OGAS_PROBE_DELAY || "").split(",")
      .map(part => part.split("=")).filter(([path, ms]) => path && Number(ms) > 0));
    report.delaySpec = delays;
    await app.evaluate(({ ipcMain }, delays) => {
      const original = ipcMain._invokeHandlers.get("backend:request");
      const S = global.__fable = { messages: [], jobs: [], calls: 0 };
      S.finish = (job, text) => {
        const reply = { id: S.messages.length + 1, role: job.role, speaker: "assistant", text,
          created_at: new Date().toISOString(), job_id: job.job_id, reply_to: job.user_message_id };
        S.messages.push(reply);
        Object.assign(job, { state: "completed",
          result: { role_responses: [{ role: job.role, message: text }] },
          reply_message_id: reply.id, reply_message: reply });
        const next = S.jobs.find(item => item.state === "queued");
        if (next) next.state = "running";
      };
      const at = (i) => new Date(Date.now() - (20 - i) * 60000).toISOString();
      for (let i = 0; i < 6; i++) S.messages.push({ id: i + 1, role: "economy", speaker: i % 2 ? "assistant" : "user",
        text: i % 2 ? `第 ${i} 条部门答复：合金产量本月净增 12，矿物储备充足，建议维持当前生产排程并在下月复查。` : `第 ${i} 条玩家指示：检查合金与消费品的生产排程。`, created_at: at(i) });
      ipcMain.removeHandler("backend:request");
      ipcMain.handle("backend:request", async (event, request) => {
        const p = String((request && request.path) || ""), m = String((request && request.method) || "GET").toUpperCase();
        // T324 writes are captured and refused by this test boundary. They never
        // reach the platform or Native. The other probes keep the real endpoint.
        if (S.military && /\/military\/\d+(\?|$)/.test(p)) {
          if (m === "POST") {
            S.militaryPosts.push(request.body);
            return { ok: false, error: { message: "T324 synthetic military refusal" } };
          }
          S.militaryReads++;
          return { ok: true, data: structuredClone(S.military) };
        }
        if (/\/empires\/\d+\/chat(\?|$)/.test(p)) {
          S.calls++;
          if (m === "POST") {
            const job_id = "fable-job-" + S.jobs.length;
            const user = { id: S.messages.length + 1, role: request.body.role, speaker: "user",
              text: request.body.message, client_message_id: request.body.client_message_id,
              created_at: new Date().toISOString(), job_id: job_id };
            const job = { job_id, kind: "chat", country_id: 0, role: user.role, user_message_id: user.id,
              state: S.jobs.some(item => item.state === "running") ? "queued" : "running", created_at: user.created_at };
            S.messages.push(user);
            S.jobs.push(job);
            return { ok: true, data: { job, user_message: user, messages: S.messages.slice() } };
          }
          return { ok: true, data: { messages: S.messages.slice(), jobs: S.jobs.slice() } };
        }
        if (/\/jobs\/fable-job/.test(p)) {
          S.calls++;
          return { ok: true, data: { job: S.jobs.find(job => job.job_id === p.split("/").at(-1)) } };
        }
        if (m === "GET") {
          const key = Object.keys(delays).find(fragment => p.includes(fragment));
          if (key) {
            const ms = Number(delays[key]);
            delete delays[key];
            await new Promise(resolve => setTimeout(resolve, ms));
          }
        }
        const result = await original(event, request);
        if (!result?.ok || m !== "GET") return result;
        if (p.endsWith("/status")) {
          return { ...result, data: { ...result.data, rules_index: { stage: "ready" },
            session: { ...result.data.session, read_only_planning: true, write_allowed: false } } };
        }
        if (p.endsWith("/empire_selection")) {
          return { ...result, data: { ...result.data, manage_player: true } };
        }
        if (p.endsWith("/empires/0/health")) {
          return { ...result, data: { ...result.data, config_setup_errors: [],
            roles: { ...result.data.roles, economy: { configured: true } } } };
        }
        return result;
      });
    }, delays);

    const instrument = (target = page) => target.evaluate(() => {
      const M = window.__probe = { added: 0, removed: 0, text: 0, anim: {}, removedMsg: 0, addedMsg: 0, removedJob: 0, t0: performance.now(), perSecond: {}, removedByHost: {} };
      const bump = (n) => { const s = Math.floor((performance.now() - M.t0) / 1000); M.perSecond[s] = (M.perSecond[s] || 0) + n; };
      const cls = (n) => (n.nodeType === 1 ? (typeof n.className === "string" ? n.className : "") : "");
      const hostKey = (n) => {
        let cur = n.nodeType === 1 ? n : n.parentElement;
        while (cur) {
          const c = typeof cur.className === "string" ? cur.className.split(/\s+/).filter(Boolean).slice(0, 2).join(".") : "";
          if (c) return `${cur.tagName.toLowerCase()}.${c}`;
          cur = cur.parentElement;
        }
        return "root";
      };
      M.observer = new MutationObserver((records) => {
        for (const r of records) {
          if (r.type === "characterData") { M.text++; continue; }
          for (const n of r.addedNodes) { if (n.nodeType === 1) { M.added++; bump(1); if (/\bmsg\b|\bc-msg\b/.test(cls(n))) M.addedMsg++; } else M.text++; }
          for (const n of r.removedNodes) { if (n.nodeType === 1) { M.removed++; const hk = hostKey(n); M.removedByHost[hk] = (M.removedByHost[hk] || 0) + 1; const own = `${n.tagName.toLowerCase()}.${(typeof n.className === "string" ? n.className.split(/\s+/).filter(Boolean).slice(0, 3).join(".") : "") || "nocls"}`; M.removedNodes = M.removedNodes || {}; const rk = `${own} in ${hk} [${(n.textContent || "").replace(/\s+/g, " ").trim().slice(0, 48)}]`; M.removedNodes[rk] = (M.removedNodes[rk] || 0) + 1; if (/\bmsg\b|\bc-msg\b/.test(cls(n))) M.removedMsg++; if (/\bjob-card\b/.test(cls(n))) M.removedJob++; } }
        }
      });
      M.observer.observe(document.body, { subtree: true, childList: true, characterData: true });
      M.onAnim = (e) => { const k = `${e.animationName}@${(e.target.className && String(e.target.className).split(" ")[0]) || e.target.tagName}`; M.anim[k] = (M.anim[k] || 0) + 1; };
      document.addEventListener("animationstart", M.onAnim, true);
    });
    const collect = (target = page) => target.evaluate(() => {
      const M = window.__probe; M.observer.disconnect(); document.removeEventListener("animationstart", M.onAnim, true);
      return { seconds: Math.round((performance.now() - M.t0) / 100) / 10, elementsAdded: M.added, elementsRemoved: M.removed, textChanges: M.text,
        msgAdded: M.addedMsg, msgRemoved: M.removedMsg, jobCardRemoved: M.removedJob, animationStarts: M.anim, addedPerSecond: M.perSecond, removedByHost: M.removedByHost, removedNodes: M.removedNodes || {} };
    });
    const go = async (route) => {
      await page.evaluate((r) => { location.hash = `#/${r}`; }, route);
      await page.waitForFunction((r) => document.querySelector(`.rail [data-page="${r.split("/")[0]}"]`)?.getAttribute("aria-current") === "page", route);
      await sleep(4000);
    };

    const settle = require("./stability-readiness.cjs");
    const waitForQuiet = (target = page, { cap = 45000, tab, slices } = {}) => target.evaluate(settle, { cap, tab, slices });
    // An unavailable diplomacy page can legitimately have no contacts and
    // therefore no diplomacy poll. Slice states are diagnostic only.
    const pageSlices = {
      overview: ["overview"], command: ["overview", "plans", "executions"], military: ["military"],
      diplomacy: ["diplomacy"], modules: ["modules"], settings: ["status"],
    };
    report.unmeasured = {};
    await go("overview");
    report.settle = await waitForQuiet(page, { cap: 60000 });

    // 1) Idle pages: nothing is being changed by anyone; 20 s of ordinary polling.
    for (const route of ["overview", "command", "military", "diplomacy", "modules", "settings"]) {
      await go(route);
      const ready = await waitForQuiet(page, { slices: pageSlices[route] });
      report.pages[route] = { ready };
      if (!ready.ready) { report.unmeasured[route] = ready; continue; }
      await instrument(); await sleep(20000);
      report.pages[route] = { ...report.pages[route], ...(await collect()) };
      await page.screenshot({ path: path.join(out, `${route}.png`) });
    }

    // T324) Real form nodes, real map pointer picks, ordinary polling, real IPC
    // request capture. Planning uses the app's real platform gate; all military
    // responses in this case are synthetic UI evidence, never game acceptance.
    report.militaryForms = { syntheticGate: false, nativeWrites: false };
    const militaryFixture = await page.evaluate(() => {
      const ctx = window.__ogasBridge;
      const fleets = ctx.store.get('military').data?.fleets;
      if (!Array.isArray(fleets)) throw new Error('T324 current military FleetState list unavailable');
      const groupFleetIds = fleets.filter((f) => f.combat_group_eligibility?.planning_allowed === true).slice(0, 2).map((f) => f.fleet_id);
      if (groupFleetIds.length !== 2) throw new Error('T324 fixture needs two current plannable combat fleets');
      return { fleets, groupFleetIds };
    });
    await app.evaluate((_, fixture) => {
      const S = global.__fable;
      S.military = { fleets: fixture.fleets, operations: [], groups: [
        { group_id: "t324-g1", name: "T324 First", role: "ASSAULT", flagship_fleet_id: fixture.groupFleetIds[0], member_fleet_ids: [] },
        { group_id: "t324-g2", name: "T324 Second", role: "FOLLOW_ON", flagship_fleet_id: fixture.groupFleetIds[1], member_fleet_ids: [] },
      ] };
      S.militaryPosts = []; S.militaryReads = 0;
    }, militaryFixture);
    report.militaryForms.planningGate = await page.evaluate(() => window.__ogasBridge.can("platform"));
    if (!report.militaryForms.planningGate.ok) throw new Error(`T324 platform planning gate: ${report.militaryForms.planningGate.reason}`);
    await go("military");
    await page.evaluate(async () => { await window.__ogasBridge.data.refresh("military"); });
    const milText = (key) => page.evaluate((k) => window.__ogasBridge.t(k), key);
    const milButton = async (key, root = page) => root.getByRole("button", { name: await milText(key), exact: true });
    const milStep = (n) => page.locator(`.mil-inspector .step[data-n="${n}"]`);
    const pickSystem = async (id) => {
      await page.evaluate((sid) => { window.__ogasBridge.maps.military.focusSystems([sid]); }, id);
      await sleep(100);
      const point = await page.evaluate((sid) => window.__ogasBridge.maps.military.screenPoint(sid), id);
      if (!point) throw new Error(`T324 map point unavailable: ${id}`);
      await page.mouse.click(point.x, point.y);
    };
    const route = await page.evaluate(() => {
      const g = window.__ogasBridge.galaxy;
      const edge = [...g.adjacency].find(([id, neighbors]) => neighbors.size && g.system(id));
      if (!edge) throw new Error("T324 fixture has no observed hyperlane");
      return [edge[0], [...edge[1]][0]].map((id) => ({ id, name: g.system(id).name }));
    });
    await (await milButton("mil.new_operation")).click();
    await milStep(1).locator("input").fill("T324 typed before picking");
    await pickSystem(route[0].id);
    await milStep(2).locator(".sys-tag").filter({ hasText: route[0].name }).waitFor();
    await pickSystem(route[1].id);
    await milStep(3).locator(".sys-tag").filter({ hasText: route[1].name }).waitFor();
    report.militaryForms.mapRefresh = await milStep(4).innerText();
    await milStep(6).locator("input").nth(0).fill("2300");
    await milStep(7).locator("select").selectOption("t324-g2");
    // Force a legal redraw after selection and verify the selected option survives.
    await (await milButton("mil.pick_on_map", milStep(3))).click();
    await pickSystem(route[1].id);
    report.militaryForms.groupAfterMapPick = await milStep(7).locator("select").inputValue();
    await milStep(6).locator("input").nth(1).fill("1700");
    await milStep(6).locator("details").evaluate((el) => { el.open = true; });
    await milStep(6).locator("details input").fill("2.5");
    await milStep(6).locator("input").nth(0).fill("3100");
    await milStep(1).locator("input").fill("T324 latest name");
    await milStep(1).locator("input").focus();
    await page.evaluate(() => {
      const form = document.querySelector(".mil-inspector .stepper");
      window.__t324Nodes = { form, name: form.querySelector('.step[data-n="1"] input'), power: form.querySelector('.step[data-n="6"] input'), group: form.querySelector("select") };
    });
    await waitForQuiet();
    await instrument();
    const readsBefore = await app.evaluate(() => global.__fable.militaryReads);
    await sleep(14000);
    report.militaryForms.quiet = await collect();
    report.militaryForms.polls = (await app.evaluate(() => global.__fable.militaryReads)) - readsBefore;
    report.militaryForms.stable = await page.evaluate(() => {
      const n = window.__t324Nodes, form = document.querySelector(".mil-inspector .stepper");
      return { sameForm: n.form === form, sameName: n.name === form.querySelector('.step[data-n="1"] input'), samePower: n.power === form.querySelector('.step[data-n="6"] input'), sameGroup: n.group === form.querySelector("select"), focused: document.activeElement === n.name,
        name: n.name.value, power: n.power.value, group: n.group.value };
    });
    await (await milButton("mil.create_operation")).click();
    await page.locator(".mil-inspector .act-status.refused").filter({ hasText: "T324 synthetic military refusal" }).waitFor();
    report.militaryForms.posted = await app.evaluate(() => global.__fable.militaryPosts);
    report.militaryForms.expected = { name: "T324 latest name", group_id: "t324-g2", required_power: 3100, flank_required_power: 1700, weights: { [route[1].id]: 2.5 }, attack_line: route.map((s) => s.id) };
    await page.screenshot({ path: path.join(out, "military-form-submitted.png") });
    await (await milButton("common.cancel", page.locator(".mil-inspector"))).click();
    await page.getByRole("tab", { name: new RegExp(await milText("mil.tab.groups")) }).click();
    await (await milButton("mil.new_group")).click();
    const groupField = async (key) => page.locator(".mil-inspector .field").filter({ has: page.getByText(await milText(key), { exact: true }) });
    await page.locator('.mil-inspector input[type="text"]').fill("T324 group typed");
    await (await milButton("mil.role.FOLLOW_ON")).click();
    await (await milButton("mil.formation_2")).click();
    report.militaryForms.groupControls = {
      rolePressed: await (await milButton("mil.role.FOLLOW_ON")).getAttribute("aria-pressed"),
      formationPressed: await (await milButton("mil.formation_2")).getAttribute("aria-pressed"),
    };
    const flagship = await groupField("mil.flagship");
    const flagshipId = await flagship.locator('option[value]:not([value=""])').first().getAttribute("value");
    await flagship.locator("select").selectOption(flagshipId);
    const anchor = page.getByRole("group", { name: await milText("mil.anchor"), exact: true });
    try {
      await (await milButton("mil.pick_on_map", anchor)).click(); await pickSystem(route[0].id);
      await anchor.locator(".sys-tag").filter({ hasText: route[0].name }).waitFor();
    } catch (error) {
      report.militaryForms.anchorFailure = await page.evaluate(() => ({
        inspector: document.querySelector('.mil-inspector')?.outerHTML,
        buttons: [...document.querySelectorAll('.mil-inspector button')].map((b) => ({ text: b.textContent, ariaLabel: b.getAttribute('aria-label'), labels: [...b.labels || []].map((label) => label.textContent) })),
        pickbar: document.querySelector('.mil-pickbar')?.textContent,
      }));
      await page.screenshot({ path: path.join(out, 'military-group-anchor-failure.png'), fullPage: true });
      throw error;
    }
    await page.locator('.mil-inspector input[type="text"]').focus();
    await page.evaluate(() => { window.__t324GroupName = document.querySelector('.mil-inspector input[type="text"]'); window.__t324Flagship = document.querySelector(".mil-inspector select"); });
    await waitForQuiet(); await instrument();
    const groupReadsBefore = await app.evaluate(() => global.__fable.militaryReads);
    await sleep(14000);
    report.militaryForms.groupQuiet = await collect();
    report.militaryForms.groupPolls = (await app.evaluate(() => global.__fable.militaryReads)) - groupReadsBefore;
    report.militaryForms.groupStable = await page.evaluate(() => ({ sameName: window.__t324GroupName === document.querySelector('.mil-inspector input[type="text"]'), sameFlagship: window.__t324Flagship === document.querySelector(".mil-inspector select"), name: window.__t324GroupName.value, flagship: window.__t324Flagship.value, focused: document.activeElement === window.__t324GroupName }));
    report.militaryForms.flagshipId = flagshipId;
    await (await milButton("common.cancel", page.locator(".mil-inspector"))).click();
    await app.evaluate(() => { global.__fable.military = null; });
    await page.evaluate(async () => { await window.__ogasBridge.data.refresh("military"); });

    // 2) Chat with a running job: messages do not change for 15 s.
    await go("command/economy");
    await page.evaluate(async () => { await window.__ogasBridge.conversation.load(); });
    await sleep(1500);
    // Scroll-geometry sampler: captures the timeline of the echo appearing and
    // the job card growing in, so follow-failures can be attributed precisely.
    await page.evaluate(() => {
      const list = document.querySelector(".messages");
      window.__scrollLog = [];
      const snap = (why) => window.__scrollLog.push({ t: Math.round(performance.now()), why,
        top: list.scrollTop, height: list.scrollHeight, client: list.clientHeight,
        msgs: list.querySelectorAll(".msg").length, card: !!document.querySelector(".job-card"),
        cardH: document.querySelector(".job-slot")?.clientHeight || 0 });
      snap("start");
      let scheduled = false;
      const mo = new MutationObserver(() => { if (!scheduled) { scheduled = true; setTimeout(() => { scheduled = false; snap("mutation"); }, 30); } });
      mo.observe(document.body, { subtree: true, childList: true });
      list.addEventListener("scroll", () => snap("scroll-event"));
      new ResizeObserver(() => snap("resize")).observe(list);
      window.__scrollSampler = { stop: () => mo.disconnect() };
    });
    await page.evaluate(() => { window.__ogasBridge.conversation.send("economy", "把合金产量提高一档，并说明代价。"); });
    await sleep(3000);
    report.chat.msgCountAtStart = await page.locator(".msg").count();
    // The job card grows in below the list; the newest message must stay visible
    // while the reader is at the bottom (T-274 acceptance item 1).
    report.chat.newestVisibleAfterSend = await page.evaluate(() => {
      const list = document.querySelector(".messages"); if (!list) return null;
      const rows = [...list.querySelectorAll(".msg")]; const last = rows[rows.length - 1]; if (!last) return null;
      const lr = list.getBoundingClientRect(), mr = last.getBoundingClientRect();
      const geo = { scrollTop: list.scrollTop, scrollHeight: list.scrollHeight, clientHeight: list.clientHeight, listBottom: lr.bottom, msgBottom: mr.bottom, msgTop: mr.top };
      geo.visible = mr.bottom <= lr.bottom + 1 && mr.top >= lr.top - 1;
      return geo;
    });
    report.chat.scrollLog = await page.evaluate(() => { window.__scrollSampler?.stop(); return window.__scrollLog; });
    await page.evaluate(() => { window.__firstMsg = document.querySelector(".msg"); window.__jobCard = document.querySelector(".job-card"); });
    await instrument();
    for (let i = 0; i < 5; i++) { await sleep(3000); await page.screenshot({ path: path.join(out, `chat-running-${i}.png`) }); }
    report.chat.running = await collect();
    report.chat.sameFirstMsgNode = await page.evaluate(() => window.__firstMsg === document.querySelector(".msg"));
    report.chat.sameJobCardNode = await page.evaluate(() => window.__jobCard === document.querySelector(".job-card"));
    report.chat.jobClockText = await page.evaluate(() => document.querySelector(".job-card .row .num")?.textContent || null);
    report.chat.backendCalls = await app.evaluate(() => global.__fable.calls);

    // 3) The job completes and one reply arrives.
    await instrument();
    await app.evaluate(() => global.__fable.finish(global.__fable.jobs[0], "已评估：提高一档需每月多耗 30 矿物，当前储备可支撑 14 个月。"));
    await sleep(6000);
    report.chat.onReply = await collect();
    report.chat.msgCountAtEnd = await page.locator(".msg").count();
    report.chat.sameFirstMsgNodeAfterReply = await page.evaluate(() => window.__firstMsg === document.querySelector(".msg"));
    await page.screenshot({ path: path.join(out, "chat-after-reply.png") });

    // 4) Scroll position is kept when the reader has scrolled up during a running job.
    await page.evaluate(() => { window.__ogasBridge.conversation.send("economy", "再检查一次消费品。"); });
    await sleep(2500);
    report.chat.scroll = await page.evaluate(async () => {
      const list = document.querySelector(".msg")?.parentElement; if (!list) return null;
      const before = { top: list.scrollTop, height: list.scrollHeight, client: list.clientHeight };
      list.scrollTop = 0; list.dispatchEvent(new Event("scroll"));
      await new Promise((r) => setTimeout(r, 5000));
      return { before, afterTop: list.scrollTop };
    });

    // Before replying, submit the same text again through the desktop composer.
    const again = page.locator("#page-command .composer textarea");
    await again.fill("再检查一次消费品。");
    await page.locator("#page-command").getByRole("button", { name: "发送", exact: true }).click();
    const lastTwo = page.locator(".msg.user").filter({ hasText: "再检查一次消费品。" });
    await lastTwo.last().getByText("已收到 · 排队中", { exact: true }).waitFor();
    await lastTwo.first().getByText("部门处理中", { exact: true }).waitFor();
    report.chat.independentSameTextStates = await lastTwo.evaluateAll(nodes => nodes.map(node => ({
      message: node.getAttribute("data-message-id"), job: node.getAttribute("data-job-id"),
      state: node.querySelector(".msg-delivery").textContent,
    })));
    await page.screenshot({ path: path.join(out, "chat-two-identical-requests.png") });
    await app.evaluate(() => {
      const S = global.__fable;
      S.finish(S.jobs[1], "第一条检查完毕。");
      S.finish(S.jobs[2], "第二条检查完毕。");
    });
    await page.getByText("第二条检查完毕。", { exact: true }).waitFor();

    // 5) The in-game overlay: same measurement as the main window, on comms,
    // notices and tasks. The overlay is a real second BrowserWindow created by
    // the desktop's own OverlayController; no game needed, the synthetic
    // backend feeds it exactly like the bridge.
    report.overlay = {};
    try {
      await page.evaluate(async () => { await window.ogasDesktop.overlay.configure({ enabled: true }); });
      await sleep(1500);
      const windows = await app.windows();
      let ovPage = null;
      for (const w of windows) { if (w.url().includes("overlay.html")) { ovPage = w; break; } }
      if (!ovPage) throw new Error(`overlay window not found among ${windows.map((w) => w.url()).join(",")}`);
      ovPage.setDefaultTimeout(60000);
      await ovPage.evaluate(async () => { await window.ogasDesktop.overlay.setExpanded(true); });
      // The scripted conversation belongs to the economy department; the
      // overlay's addressee defaults to the supreme leader, so address the
      // economy department first (the select drives the same setRole path a
      // player uses).
      await ovPage.waitForSelector(".c-to select");
      await ovPage.evaluate(() => {
        const sel = document.querySelector(".c-to select");
        sel.value = "economy";
        sel.dispatchEvent(new Event("change", { bubbles: true }));
      });
      // The comms tab needs identity + a chat load; polls settle within a few seconds.
      await ovPage.waitForFunction(() => document.querySelectorAll(".c-msg").length >= 6, null, { timeout: 60000 });
      report.overlay.commsReady = await waitForQuiet(ovPage, { tab: "comms" });
      report.overlay.msgCountAtStart = await ovPage.locator(".c-msg").count();

      // 5a) Send one message through the overlay's own composer; the job card
      // line appears below the list, the newest message must stay visible.
      await ovPage.evaluate(() => {
        const area = document.querySelector(".c-compose textarea");
        area.value = "把合金产量再提高一档。";
        area.dispatchEvent(new Event("input", { bubbles: true }));
      });
      await sleep(300);
      await ovPage.evaluate(() => { document.querySelector(".c-send").click(); });
      await sleep(3000);
      report.overlay.newestVisibleAfterSend = await ovPage.evaluate(() => {
        const list = document.querySelector(".c-msgs"); if (!list) return null;
        const rows = [...list.querySelectorAll(".c-msg")]; const last = rows[rows.length - 1]; if (!last) return null;
        const lr = list.getBoundingClientRect(), mr = last.getBoundingClientRect();
        const geo = { scrollTop: list.scrollTop, scrollHeight: list.scrollHeight, clientHeight: list.clientHeight, listBottom: lr.bottom, msgBottom: mr.bottom, msgTop: mr.top };
        geo.visible = mr.bottom <= lr.bottom + 1 && mr.top >= lr.top - 1;
        return geo;
      });
      await ovPage.evaluate(() => { window.__firstMsg = document.querySelector(".c-msg"); window.__jobLamp = document.querySelector(".c-job .lamp"); });
      await instrument(ovPage);
      await sleep(15000);
      report.overlay.running = await collect(ovPage);
      report.overlay.sameFirstMsgNode = await ovPage.evaluate(() => window.__firstMsg === document.querySelector(".c-msg"));
      report.overlay.sameJobLampNode = await ovPage.evaluate(() => window.__jobLamp && window.__jobLamp === document.querySelector(".c-job .lamp"));
      await ovPage.screenshot({ path: path.join(out, "overlay-comms-running.png") });

      // 5b) Scroll-up must not be pulled back while the job runs.
      report.overlay.scroll = await ovPage.evaluate(async () => {
        const list = document.querySelector(".c-msgs"); if (!list) return null;
        list.scrollTop = 0; list.dispatchEvent(new Event("scroll"));
        await new Promise((r) => setTimeout(r, 4000));
        return { afterTop: list.scrollTop };
      });

      // 5c) Reply arrives: exactly one new message node.
      await ovPage.evaluate(() => { const l = document.querySelector(".c-msgs"); if (l) l.scrollTop = l.scrollHeight; });
      await instrument(ovPage);
      await app.evaluate(() => { const S = global.__fable; S.finish(S.jobs.at(-1), "已评估：再提一档需要每月额外支出，储备可支撑 9 个月。"); });
      // The overlay chat poller runs every 8 s; give it two cycles.
      await sleep(11000);
      report.overlay.onReply = await collect(ovPage);

      // 5d) Notices and tasks tabs with unchanged data.
      for (const tab of ["notices", "tasks"]) {
        await ovPage.evaluate((tb) => { document.querySelector(`#tab-${tb}`).click(); }, tab);
        const ready = await waitForQuiet(ovPage, { tab });
        report.overlay[tab + "Ready"] = ready;
        if (!ready.ready) { report.unmeasured["overlay-" + tab] = ready; continue; }
        await instrument(ovPage);
        await sleep(15000);
        report.overlay[tab] = await collect(ovPage);
        await ovPage.screenshot({ path: path.join(out, `overlay-${tab}.png`) });
      }
    } catch (e) { report.overlay.error = String(e && e.stack || e); }
  } catch (e) { report.errors.push(String(e && e.stack || e)); }
  fs.writeFileSync(path.join(out, "report.json"), JSON.stringify(report, null, 2));
  await app.close().catch(() => {});
  // Stability assertions: with unchanged data, nothing may be replaced or replayed.
  const failures = [];
  const pair = report.chat.independentSameTextStates || [];
  if (pair.length !== 2 || !pair.every(row => row.message && row.job) ||
      pair[0].message === pair[1].message || pair[0].job === pair[1].job) {
    failures.push("identical requests must have different messages, jobs and visible progress");
  }
  const military = report.militaryForms;
  if (!military?.posted) failures.push("T324 military form probe did not finish");
  else {
    for (const key of ["quiet", "groupQuiet"]) {
      const q = military[key];
      if (!q || q.elementsAdded || q.elementsRemoved) failures.push(`T324 ${key}: unchanged polling rebuilt DOM: ${JSON.stringify(q)}`);
    }
    if (!(military.polls >= 2 && military.groupPolls >= 2)) failures.push("T324 expected at least two polls in each military form");
    for (const [key, value] of Object.entries(military.stable || {})) if (typeof value === "boolean" && !value) failures.push(`T324 operation ${key} lost`);
    for (const [key, value] of Object.entries(military.groupStable || {})) if (typeof value === "boolean" && !value) failures.push(`T324 group ${key} lost`);
    if (military.groupAfterMapPick !== "t324-g2" || military.stable?.group !== "t324-g2") failures.push("T324 selected group lost during map pick or polling");
    if (military.stable?.name !== "T324 latest name" || military.stable?.power !== "3100") failures.push("T324 typed operation fields changed during polling");
    if (military.groupStable?.name !== "T324 group typed" || military.groupStable?.flagship !== military.flagshipId) failures.push("T324 typed group fields changed during polling");
    if (military.groupControls?.rolePressed !== "true" || military.groupControls?.formationPressed !== "true") failures.push("T324 group role or formation failed to refresh");
    const posted = military.posted;
    if (posted.length !== 1 || posted[0].operation !== "create_operation") failures.push(`T324 unexpected posts: ${JSON.stringify(posted)}`);
    for (const [key, value] of Object.entries(military.expected)) if (JSON.stringify(posted[0]?.[key]) !== JSON.stringify(value)) failures.push(`T324 latest ${key} not posted: ${JSON.stringify(posted[0]?.[key])}`);
  }
  const r = report.chat.running;
  if (r) {
    if (r.msgRemoved > 0) failures.push(`messages replaced while unchanged: ${r.msgRemoved}`);
    if (r.jobCardRemoved > 0) failures.push(`job card replaced while unchanged: ${r.jobCardRemoved}`);
    const msgIn = Object.entries(r.animationStarts || {}).filter(([k]) => k.startsWith("msg-in"));
    if (msgIn.length) failures.push(`msg-in replayed: ${JSON.stringify(msgIn)}`);
  }
  const reply = report.chat.onReply;
  if (reply && reply.msgAdded !== 1) failures.push(`reply should add exactly one message node, got ${reply && reply.msgAdded}`);
  if (report.chat.sameFirstMsgNode === false) failures.push("first message node replaced during polling");
  if (report.chat.sameJobCardNode === false) failures.push("job card node replaced during polling");
  if (report.chat.newestVisibleAfterSend && report.chat.newestVisibleAfterSend.visible === false)
    failures.push(`newest message hidden behind job card: ${JSON.stringify(report.chat.newestVisibleAfterSend)}`);
  if (report.chat.scroll && report.chat.scroll.afterTop !== 0) failures.push("reader who scrolled up was pulled back to the bottom");
  for (const [route, p] of Object.entries(report.pages || {})) {
    if ((p.elementsRemoved || 0) > 0) failures.push(`${route}: ${p.elementsRemoved} elements replaced while data was unchanged`);
  }
  const ov = report.overlay || {};
  if (ov.error) failures.push(`overlay probe error: ${ov.error}`);
  if (ov.running) {
    if (ov.running.msgRemoved > 0) failures.push(`overlay messages replaced while unchanged: ${ov.running.msgRemoved}`);
    if ((ov.running.elementsRemoved || 0) > 0) failures.push(`overlay comms: ${ov.running.elementsRemoved} elements replaced while data was unchanged`);
    const msgIn = Object.entries(ov.running.animationStarts || {}).filter(([k]) => /msg/.test(k));
    if (msgIn.length) failures.push(`overlay message entry animation replayed: ${JSON.stringify(msgIn)}`);
  }
  if (ov.onReply && ov.onReply.msgAdded !== 1) failures.push(`overlay reply should add exactly one message node, got ${ov.onReply && ov.onReply.msgAdded}`);
  if (ov.sameFirstMsgNode === false) failures.push("overlay first message node replaced during polling");
  if (ov.sameJobLampNode === false) failures.push("overlay job line lamp replaced during polling");
  if (ov.newestVisibleAfterSend && ov.newestVisibleAfterSend.visible === false)
    failures.push(`overlay newest message hidden behind job line: ${JSON.stringify(ov.newestVisibleAfterSend)}`);
  if (ov.scroll && ov.scroll.afterTop !== 0) failures.push("overlay reader who scrolled up was pulled back to the bottom");
  for (const tab of ["notices", "tasks"]) {
    if (ov[tab] && (ov[tab].elementsRemoved || 0) > 0) failures.push(`overlay ${tab}: ${ov[tab].elementsRemoved} elements replaced while data was unchanged`);
  }
  if (report.errors.length) failures.push(`page errors: ${report.errors.join(" | ")}`);
  console.log(JSON.stringify({ output: out, report: path.join(out, "report.json"), failures, unmeasured: Object.keys(report.unmeasured || {}) }, null, 2));
  process.exit(failures.length ? 1 : 0);
})();
