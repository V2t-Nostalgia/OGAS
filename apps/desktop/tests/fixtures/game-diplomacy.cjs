"use strict";

const selectorProjection = require("./game-diplomacy-selectors.json");

const proposals = ["research_agreement", "commercial_pact", "migration_treaty", "non_aggression_pact",
  "defensive_pact", "guarantee_independence", "close_borders", "open_borders", "embassy"];
const assignments = ["improve_relations", "harm_relations", "federation", "galactic_community", "first_contact"];
const choice = (name, value, label) => ({ name, type: "choice", options: [{ value, label }] });
const action = (id, group, action_type, target, inputs = [], authorization = "granted", title = null) =>
  ({ id, group, action_type, target, inputs, title, authorization, qualification: "edition", candidate_available: true });

function makeFixture(session_id, locale = "en") {
  const zh = locale === "zh-CN";
  const actions = [
    ...proposals.map(id => action(id, "proposals", "propose_diplomatic_action", { proposal: id },
      [choice("target_country_id", 8, "Veyra Directorate")], id === "open_borders" ? "off" : "granted")),
    ...assignments.map(id => action(id, "assignments", "assign_diplomatic_leader", { duty: id,
      ...(id === "galactic_community" ? { destination_id: null } : {}) },
    [choice("leader_id", 55, "Hana Yamashita"),
      ...(id === "galactic_community" ? [] : [choice("destination_id", 8, "Veyra Directorate")])])),
    action("respond/13510798882111488/accept", "responses", "respond_to_diplomatic_action",
      { pending_action_id: "13510798882111488", accept: true }),
    action("respond/13510798882111488/reject", "responses", "respond_to_diplomatic_action",
      { pending_action_id: "13510798882111488", accept: false }),
    action("federation-vote/327/oppose", "federation", "vote_on_diplomatic_action",
      { pending_action_id: "327", support: false }),
    action("community-vote/2/support", "community", "cast_galactic_vote", { resolution_id: 2, stance: "support" }),
    { ...action("event/17/0", "events", "select_event_option", { open_event_id: 17, option_index: 0 }, [],
      "granted", zh ? "明白了" : "Understood"), qualification: "read_only" },
  ];
  const event = { event_key: "tutorial.15", title: zh ? "教程：科学家已招募" : "Tutorial: Scientist Recruited", source: "save", saved_event_id: 2,
    status: "scheduled", date: "2205.02.09", options: [] };
  const open = { event_key: "advisor.1", title: zh ? "顾问的建议" : "An advisor's recommendation", source: "runtime",
    open_event_id: 17, status: "waiting_for_player", date: "2202.12.01" };
  const pending = [
    ["embassy", "response", zh ? "设立使馆的请求" : "Embassy request", actions[14].id, actions[15].id],
    ["federation", "federation", zh ? "舰队贡献表决" : "Fleet contribution vote", actions[16].id],
    ["assembly", "community", zh ? "工业发展" : "Industrial Development", actions[17].id],
  ].map(([id, kind, title, ...action_ids]) => ({ id, kind, title, detail: zh ? "维拉理事国" : "Veyra Directorate", action_ids, date: "2202.12.01" }));
  const receipts = ["sent", "accepted", "rejected", "pending", "unknown", "confirmed", "consumed"].map((status, i) =>
    ({ request_id: `synthetic-${i}`, operation_id: actions[i].id, action_type: actions[i].action_type,
      status, game_date: "2202.12.01", save_date: i === 3 || i === 4 ? null : "2203.01.01", target: actions[i].target }));
  return { schema: "ogas.desktop.game_diplomacy.v1", available: true, write_allowed: true, reason: null,
    session_id, country_id: 0, actions, player_events: { available: true, items: [event, open] },
    pending: { available: true, items: pending }, receipts };
}

function makeSelectorFixture(locale) {
  const data = makeFixture(selectorProjection.session_id, locale);
  data.candidate_fixture = true;
  const selectors = structuredClone(selectorProjection.actions);
  for (const entry of selectors) {
    entry.picker_field = entry.inputs[0].name;
    for (const option of entry.inputs[0].options) {
      if (entry.action_type === "propose_galactic_resolution") {
        option.label = locale === "zh-CN" ? "工人权利" : "Workers' Rights";
      } else if (locale === "zh-CN") {
        option.label = { 1: "开放联络国", 2: "主席国", 5: "联邦成员国" }[option.value];
      }
    }
  }
  data.actions.push(...selectors);
  return data;
}

module.exports = { makeFixture, makeSelectorFixture };
