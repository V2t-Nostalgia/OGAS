#!/usr/bin/env node
"use strict";

const http = require("node:http");

function argument(name) {
  const index = process.argv.indexOf(name);
  return index === -1 ? "" : process.argv[index + 1] || "";
}

const token = "desktop-test-token-0123456789";
const startedAt = new Date().toISOString();
let config = {
  roles: {
    supreme_leader: { model: { base_url: "https://models.example.invalid/supreme", model: "supreme-model", provider: "openai", transport: "responses", has_api_key: true }, system_prompt: "Lead the empire.", reasoning_effort: "low" },
    economy: { model: { base_url: "https://models.example.invalid/economy", model: "economy-model", provider: "openai", transport: "responses", has_api_key: true }, system_prompt: "Steward the economy.", reasoning_effort: "low" },
    diplomacy: { model: { base_url: "https://models.example.invalid/diplomacy", model: "diplomacy-model", provider: "openai", transport: "responses", has_api_key: true }, system_prompt: "Conduct diplomacy.", reasoning_effort: "low" },
    military: { model: { base_url: "https://models.example.invalid/military", model: "military-model", provider: "openai", transport: "responses", has_api_key: true }, system_prompt: "Command the military.", reasoning_effort: "low" },
    coordinator: { model: { base_url: "https://models.example.invalid/coordinator", model: "coordinator-model", provider: "openai", transport: "responses", has_api_key: true }, system_prompt: "Coordinate proposals.", reasoning_effort: "low" },
  },
  experts: [
    { expert_id: "expert-a", model: { base_url: "https://models.example.invalid/a", model: "expert-a-model", provider: "openai", transport: "responses", has_api_key: true } },
    { expert_id: "expert-b", model: { base_url: "https://models.example.invalid/b", model: "expert-b-model", provider: "openai", transport: "responses", has_api_key: true } },
    { expert_id: "expert-c", model: { base_url: "https://models.example.invalid/c", model: "expert-c-model", provider: "openai", transport: "responses", has_api_key: true } },
  ],
  execution_authorized: false,
  allowed_actions: ["build_building"],
  permission_revision: 2,
};
const received = [];
let moduleChecksum = "";
const chatMessages = [
  { role: "supreme_leader", content: "Report the state of the realm.", created_at: startedAt },
  { role: "military", content: "Fleet readiness is nominal.", created_at: startedAt },
];
let empireSelection = { manage_player: false, player_country_id: null, ai_country_ids: [] };
let observationEpoch = 1;
const session = {
  session_id: "desktop-fixture",
  name: "Astra Research Session",
  game_date: "2205.03.01",
  mode: "play",
  save_path: "C:\\fixtures\\Astra 2205.sav",
  game_root: "C:\\fixtures\\Stellaris",
  native_endpoint: "http://127.0.0.1:26101",
};
const empires = [
  { country_id: 1, name: "Astra Compact", enabled: true },
  { country_id: 2, name: "Veyra Directorate", enabled: true },
];

function status() {
  return {
    version: "0.7.0-test",
    session,
    empires,
    available_countries: [
      { country_id: 1, name: "Astra Compact", eligible: true, normal: true, player: true },
      { country_id: 2, name: "Veyra Directorate", eligible: true, normal: true, player: false, country_type: "default", ai_selectable: true },
      { country_id: 3, name: "Orin League", eligible: true, normal: true, player: false, country_type: "default", ai_selectable: true },
      { country_id: 4, name: "Kesh Assembly", eligible: true, normal: true, player: false, country_type: "default", ai_selectable: true },
      { country_id: 5, name: "Tarn Compact", eligible: true, normal: true, player: false, country_type: "default", ai_selectable: true },
      { country_id: 6, name: "Ilys Union", eligible: true, normal: true, player: false, country_type: "default", ai_selectable: true },
      { country_id: 7, name: "Rook Mandate", eligible: true, normal: true, player: false, country_type: "default", ai_selectable: true },
      { country_id: 8, name: "Fallen Keepers", eligible: false, normal: false, player: false, country_type: "fallen_empire", ai_selectable: false, ineligible_reason: "special_country_type" },
      { country_id: 9, name: "Awakened Keepers", eligible: false, normal: false, player: false, country_type: "awakened_fallen_empire", ai_selectable: false, ineligible_reason: "special_country_type" },
      { country_id: 10, name: "Trade Enclave", eligible: false, normal: false, player: false, country_type: "enclave", ai_selectable: false, ineligible_reason: "special_country_type" },
    ],
    empire_selection: empireSelection,
    observation_epoch: observationEpoch,
    jobs: [],
    errors: {},
    services: { backend: "running", scheduler: "manual", diplomacy: "inactive" },
    modules: [{ module_id: "galaxy_meeting" }],
  };
}

function planPayload() {
  return {
    schema: "iag.harness.empire.v1",
    config_setup_errors: [],
    plans: [{
      role: "economy",
      plan_id: "plan-fixture-1",
      status: "active",
      updated_at: "2026-10-21T18:00:00Z",
      plan: {
        title: "Stabilize the energy grid",
        objective: "Keep reserves positive through the next cycle.",
        tasks: [
          { node_id: "n1", title: "Build a generator district", state: "verified", action: { action_type: "build_building" } },
          { node_id: "n2", title: "Review energy policy", state: "planned", action: { action_type: "set_policy" } },
        ],
      },
    }],
    schedule: [],
    intents: [],
    corrections: [],
    recent_audit: [],
  };
}

function militaryPayload() {
  const ring = Array.from({ length: 20 }, (_, index) => {
    const angle = index / 20 * Math.PI * 2;
    return {
      system_id: index + 5,
      display_name_hint: `S${String(index + 5).padStart(2, "0")}`,
      position: { x: Math.cos(angle) * 330, y: Math.sin(angle) * 220 },
      enemy_power: index % 6 === 0 ? 120 : null,
    };
  });
  const ringEdges = ring.flatMap((system, index) => [{
    source: system.system_id,
    target: ring[(index + 1) % ring.length].system_id,
  }]);
  return {
    operations: [{
      operation_id: "op-fixture-1",
      name: "Northern crossing",
      status: "MANEUVERING",
      revision: 2,
      plan: {
        operation_id: "op-fixture-1",
        name: "Northern crossing",
        trunk: [1, 2, 3],
        formal_targets: [3, 4],
        left_flank_system_ids: [4],
        right_flank_system_ids: [],
        tasks: [
          { task_id: "t1", system_id: 3, role: "ASSAULT", state: "VERIFIED", group_id: "group-1" },
          { task_id: "t2", system_id: 4, role: "FLANK", state: "PLANNED", group_id: "group-1" },
        ],
        groups: [{ group_id: "group-1", role: "ASSAULT", flagship_fleet_id: 11, member_fleet_ids: [12, 13], formation_level: 2, anchor_system_id: 1, allow_emergency_reserve: false }],
      },
      groups: {
        "group-1": { group_id: "group-1", role: "ASSAULT", flagship_fleet_id: 11, member_fleet_ids: [12, 13], formation_level: 2, anchor_system_id: 1, operational_state: "MANEUVERING", controls: {} },
      },
      progress: { completed_tasks: ["t1"], operation_done: false },
    }],
    groups: [{ group_id: "group-1", role: "ASSAULT", flagship_fleet_id: 11, member_fleet_ids: [12, 13], formation_level: 2, anchor_system_id: 1, operational_state: "MANEUVERING" }],
    map: {
      systems: [
        { system_id: 1, display_name_hint: "Sol", position: { x: -230, y: 40 }, controlled: true },
        { system_id: 2, display_name_hint: "Alpha", position: { x: 0, y: -120 }, controlled: true },
        { system_id: 3, display_name_hint: "Beta", position: { x: 250, y: 30 }, enemy_power: 350 },
        { system_id: 4, display_name_hint: "Gamma", position: { x: 0, y: 155 } },
        ...ring,
      ],
      edges: [
        { source: 1, target: 2 },
        { source: 2, target: 3 },
        { source: 2, target: 4 },
        { source: 1, target: 4 },
        { source: 1, target: 8 },
        { source: 2, target: 13 },
        { source: 3, target: 18 },
        ...ringEdges,
      ],
    },
  };
}

function diplomacyPayload() {
  return {
    mode: "offline",
    status: "active",
    session_id: "desktop-fixture",
    identity: "@astra:example.invalid",
    country: { country_id: "1", display_name: "Astra Compact", mxid: "@astra:example.invalid" },
    identities: [
      { country_id: "1", display_name: "Astra Compact", mxid: "@astra:example.invalid", control: "human" },
      { country_id: "2", display_name: "Veyra Directorate", mxid: "@veyra:example.invalid", control: "human" },
    ],
    relations: [{ from_country_id: "1", to_country_id: "2", state: "neutral", score: 4 }],
    meetings: [],
    notes: [],
    commitments: [],
    signed_documents: [],
  };
}

const server = http.createServer((request, response) => {
  const send = (statusCode, payload) => {
    const body = JSON.stringify(payload);
    response.writeHead(statusCode, { "Content-Type": "application/json; charset=utf-8", "Content-Length": Buffer.byteLength(body) });
    response.end(body);
  };
  if (request.headers.authorization !== `Bearer ${token}`) return send(401, { error: "Authentication required." });
  const url = new URL(request.url, "http://127.0.0.1");
  let body = {};
  const chunks = [];
  request.on("data", (chunk) => chunks.push(chunk));
  request.on("end", () => {
    if (chunks.length) {
      try { body = JSON.parse(Buffer.concat(chunks).toString("utf8")); } catch { return send(400, { error: "Invalid JSON." }); }
    }
    received.push({ method: request.method, path: url.pathname, body });
    const path = url.pathname.replace(/^\/api\/platform\/?/, "");
    if (request.method === "GET" && path === "status") return send(200, status());
    if (path === "session") return send(200, request.method === "POST" ? { ...session, ...body } : session);
    if (request.method === "POST" && path === "connect") return send(200, { job: { job_id: "connect-job", state: "queued" } });
    if (request.method === "POST" && path === "reload") {
      observationEpoch += 1;
      return send(200, { observation_epoch: observationEpoch, job: { job_id: "reload-job", state: "queued" } });
    }
    if (request.method === "GET" && path === "jobs/reload-job") return send(200, {
      job_id: "reload-job", state: "completed", result: { changed: true, observation_epoch: observationEpoch, game_date: session.game_date },
    });
    if (request.method === "GET" && path === "jobs/connect-job") return send(200, {
      job_id: "connect-job", state: "completed", result: { runtime: { connected: true, game_version: "4.5.2" }, session: { connected: true } },
    });
    if (request.method === "GET" && path === "empires") return send(200, { empires });
    if (request.method === "POST" && path === "empires") return send(200, body);
    if (request.method === "POST" && path === "empire_selection") {
      const allAi = new Set([2, 3, 4, 5, 6, 7]);
      if (body.manage_player === true && Number(body.player_country_id) !== 1) return send(400, { error: "Invalid player country." });
      if (!Array.isArray(body.ai_country_ids) || body.ai_country_ids.some((id) => !allAi.has(Number(id)))) return send(400, { error: "Invalid AI country." });
      empireSelection = {
        manage_player: body.manage_player === true,
        player_country_id: body.player_country_id ?? null,
        ai_country_ids: Array.isArray(body.ai_country_ids) ? [...new Set(body.ai_country_ids.map(Number))] : [],
      };
      return send(200, { selection: empireSelection });
    }
    if (path.startsWith("empires/") && path.endsWith("/config")) {
      if (request.method === "POST") config = { ...config, ...body, roles: { ...config.roles, ...(body.roles || {}) }, experts: body.experts ?? config.experts };
      return send(200, config);
    }
    if (path.startsWith("empires/") && path.endsWith("/chat")) {
      if (request.method === "POST") {
        chatMessages.push({ role: body.role, content: body.message, created_at: new Date().toISOString() });
        return send(200, { job: { job_id: "job-fixture-1", state: "queued", role: body.role }, messages: chatMessages.filter((message) => message.role === body.role) });
      }
      return send(200, { messages: chatMessages });
    }
    if (path.startsWith("empires/") && path.endsWith("/plans")) return send(200, planPayload());
    if (path === "capabilities") return send(200, { session, tools: [
      { name: "observe_empire", description: "Read the visible empire state.", domain: "general", read_only: true },
      { name: "build_building", description: "Build a building.", domain: "economy", read_only: false, verified: true },
    ] });
    if (request.method === "POST" && path === "rules/query") return send(200, { job: { job_id: "rules-job", state: "running" } });
    if (request.method === "GET" && path === "jobs/rules-job") return send(200, { job_id: "rules-job", state: "completed", result: { results: [{ id: "tech_fixture", kind: "technology", name: "Test technology", description: "Fixture result", source: "common/technology.txt" }] } });
    if (path.startsWith("military/")) {
      if (request.method === "POST") {
        if (!["create_operation", "create_group", "edit_operation", "release_task", "release_control"].includes(body.operation)) return send(400, { error: "Invalid military operation." });
        if (body.operation === "edit_operation" && (!body.operation_id || !Array.isArray(body.attack_line) || !Array.isArray(body.group_updates) || body.direction !== undefined)) return send(400, { error: "Invalid edit_operation payload." });
        if (body.operation === "create_group" && (!body.group_id || !body.role || !Number.isInteger(body.flagship_fleet_id) || !Array.isArray(body.member_fleet_ids) || !Number.isInteger(body.anchor_system_id))) return send(400, { error: "Incomplete create_group payload." });
        return send(200, { accepted: true, verified: false, operation: body.operation });
      }
      return send(200, militaryPayload());
    }
    if (path.startsWith("diplomacy/")) {
      if (request.method === "POST") return send(200, { ok: true, action: body.action });
      return send(200, diplomacyPayload());
    }
    if (path === "modules") {
      if (request.method === "POST") {
        if (body.action === "install") moduleChecksum = String(body.sha256 || "").toLowerCase();
        return send(200, { job: { job_id: "module-job", state: "queued" } });
      }
      return send(200, { modules: [{ module_id: "galaxy_meeting", version: "0.7.0a1", installed: true, enabled: false, loaded: false, restart_required: true, sha256: "a".repeat(64) }] });
    }
    if (request.method === "GET" && path === "jobs/module-job") return send(200, {
      job_id: "module-job",
      state: "completed",
      result: { version: "0.7.0a1", sha256: moduleChecksum || "b".repeat(64), enabled: true, restart_required: true },
    });
    if (request.method === "GET" && path === "settings") return send(200, { ...session, poll_seconds: 3, autonomy_enabled: false, api_key: "never-render-this" });
    if (request.method === "GET" && path === "execution") return send(200, { executions: [] });
    if (request.method === "POST" && path === "tick") return send(200, { changed: false, game_date: session.game_date, jobs: [] });
    if (request.method === "POST" && path === "shutdown") { send(200, { ok: true }); setTimeout(() => server.close(), 20); return; }
    return send(404, { error: "Unknown fixture route." });
  });
});

server.listen(Number(argument("--port")) || 0, "127.0.0.1", () => {
  const address = server.address();
  process.stdout.write(`${JSON.stringify({ event: "ready", host: "127.0.0.1", port: address.port, token })}\n`);
});

function stop() {
  server.close(() => process.exit(0));
  setTimeout(() => process.exit(0), 1500).unref();
}
process.on("SIGTERM", stop);
process.on("SIGINT", stop);
