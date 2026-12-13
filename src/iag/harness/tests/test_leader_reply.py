import json
from types import SimpleNamespace

import pytest

from iag.harness.context import BaselineResult
from iag.harness.leader_reply import LeaderReply
from iag.harness.leader_chat import LeaderChatEvidence, QUERY, decode_draft, decode_review, render_reviewed_chat
from iag.harness.planner import HimaPlanningService
from iag.harness.tests._fixtures import full_config, observation


def saved(language="zh-CN"):
    obs = observation()
    obs.state.update({"source": "save", "game_version": "4.6.0", "player_language": language, "domains": {
        "economy": {"country": {"monthly_balance": {"minerals": 40, "consumer_goods": -0.7426},
                                "stockpile": {"consumer_goods": 597.43941}},
                    "planets": [{"colony_id": 45}]},
        "military": {"systems": [{"system_id": 0, "saved_name": {"key": "NAME_Sol"}}],
                     "fleets": [{"fleet_id": 70, "ship_class": "shipclass_military", "military_power": 123.144,
                                 "stationary_installation": False, "player_controllable": True,
                                 "saved_name": {"key": "PLAYER_FLEET", "literal": True},
                                 "movement": {"current_system_id": 0}}]},
        "diplomacy": {"contacts": [{"country_id": 822}]},
    }})
    return obs.model_copy(update={"snapshot_id": "frozen-save"})


def rules():
    localized = {("NAME_Sol", "zh-CN"): "太阳", ("consumer_goods", "zh-CN"): "消费品",
                 ("NAME_Sol", "en"): "Sol", ("consumer_goods", "en"): "Consumer Goods"}
    return SimpleNamespace(package=SimpleNamespace(game_version="4.6.0", status="ready"),
                           event_choices=SimpleNamespace(label=lambda key, locale: {
                               "text": localized[(key, locale)]} if (key, locale) in localized else None))


@pytest.mark.parametrize(("text", "reason"), [
    ("这支舰队是唯一能守住首都的舰队。", "exhaustive_claim_unproved"),
    ("因为舰队在太阳，所以邻国不会进攻。", "causal_claim_unproved"),
    ("这支舰队必将守住太阳。", "future_outcome_unproved"),
    ("第 17 舰队位于天仓五。", "sentence_not_supported_by_cited_evidence"),
])
def test_leader_sentence_check_rejects_claims_beyond_cited_observation(text, reason):
    reply = LeaderReply(saved(), rules())
    item = {"text": text, "evidence_refs": ["S2"]}
    assert reply.verify(item, "defense", "S2") == reason
    assert reply.verify({"text": reply.rows["S2"].advice, "evidence_refs": ["S2"]}, "defense", "S2") is None
    assert reply.verify({"text": reply.rows["S2"].advice, "evidence_refs": ["S1"]}, "defense", "S2") == "evidence_outside_answer_scope"


def test_leader_defense_requires_threat_evidence_and_proves_scoped_ranking():
    obs = saved("en")
    reply = LeaderReply(obs, rules())
    text, keys = reply.render("defense", None, [])
    assert "I cannot make that call yet" in text and "Sol" in text and "about 123.14" in text
    assert "highest recorded power" in text
    assert reply.proof(keys)["S2"]["observation"]["fleets"][0]["fleet_id"] == 70
    obs.state["domains"]["military"]["fleets"][0]["military_power"] = None
    text, keys = LeaderReply(obs, rules()).render("defense", None, [])
    assert "highest" not in text and "opposing forces" in text


def test_leader_reply_is_explicit_about_unobserved_topics():
    reply = LeaderReply(saved(), rules())
    assert reply.render("unknown", None, []) == ("目前的存档里看不到足够的资料来回答这个问题。", [])
    just_contacts = saved()
    just_contacts.state["domains"].pop("economy")
    assert LeaderReply(just_contacts, rules()).render("resources", None, [])[1] == []


@pytest.mark.parametrize("repair", (True, False))
def test_leader_chat_revises_only_the_bad_sentence_and_preserves_the_rest(repair):
    calls = []
    obs = saved()
    approved = item("太阳的位置有舰队记录。", "fact", "fleet")
    unsafe = item("这些舰队必将守住家园。", "fact", "fleet")
    corrected = item("我看不到足够的对手兵力，无法判断能否守住家园。", "unknown", "coverage")

    def complete(endpoint, messages, *, tools, **kwargs):
        calls.append(messages)
        assert tools is None
        if len(calls) == 1:
            rows = [approved, unsafe]
        elif len(calls) == 2:
            rows = [{"index": 0, "action": "keep"},
                    {"index": 1, "action": "replace", "sentence": corrected if repair else unsafe}]
        else:
            rows = [{"index": 1, "sentence": unsafe}]
        return {"content": "\n".join(json.dumps(row) for row in rows)}

    planner = HimaPlanningService(full_config(), completion_fn=complete, rules_provider=lambda _: rules())
    outcome = planner.plan_leader(obs, BaselineResult(baseline={}), "", "", [],
                                  event_payload={"kind": "player_message", "payload": {"message": "舰队够不够守家？"}})
    assert outcome.model_calls == (2 if repair else 3) and not outcome.errors
    assert "舰队够不够守家" in calls[0][-1]["content"]
    assert "future_certainty" in calls[1][-1]["content"]
    assert outcome.player_message.startswith(approved["text"])
    assert "必将" not in outcome.player_message
    assert (corrected["text"] in outcome.player_message) is repair
    assert outcome.leader_directive is None
    first, second = outcome.player_text_audit["sentences"]
    assert first["status"] == "shown"
    assert second["status"] == ("revised" if repair else "suppressed")
    assert outcome.player_text_audit["omissions"]["count"] == (0 if repair else 1)
    if not repair:
        assert second["suppression_reason"] == "future_certainty"
        assert outcome.player_message.endswith(outcome.player_text_audit["omissions"]["notice"])


def test_local_check_failures_get_one_batch_repair_before_rendering():
    calls = []
    obs = saved("en")
    book = LeaderChatEvidence(obs, rules(), "", [])
    original = item("Sol has a recorded fleet.", "fact", "fleet", book=book)
    bad_quantity = item("Sol has recorded fleet power of 125.", "fact", "fleet", book=book)
    bad_voice = item("The defense plan is already appropriate.", "judgment", "fleet", book=book)
    repaired_fact = item("Sol has recorded fleet power of about 123.14.", "fact", "fleet", book=book)
    bad_repair = item("My priority is to refit the 99 fleets at Sol.", "judgment", "fleet", book=book)

    def complete(endpoint, messages, **kwargs):
        calls.append(messages)
        if len(calls) == 1:
            rows = [original, bad_quantity, bad_voice, bad_quantity]
        elif len(calls) == 2:
            rows = [{"index": index, "action": "keep"} for index in range(4)]
        elif len(calls) == 3:
            rows = [{"index": 0, "sentence": bad_quantity}, {"index": 1, "sentence": repaired_fact},
                    {"index": 2, "sentence": bad_repair},
                    {"index": 3, "sentence": {**repaired_fact, "evidence_refs": ["S999999"]}}]
        else:
            pytest.fail("The answer got more than one repair call.")
        return {"content": "\n".join(json.dumps(row) for row in rows)}

    planner = HimaPlanningService(full_config(), completion_fn=complete, rules_provider=lambda _: rules())
    outcome = planner.plan_leader(obs, BaselineResult(baseline={}), "", "", [],
                                  event_payload={"kind": "player_message", "payload": {"message": "Is Sol ready?"}})
    assert outcome.model_calls == 3 and not outcome.errors
    payload = json.loads(calls[2][-1]["content"].splitlines()[-1])
    assert [row["index"] for row in payload["rejected"]] == [1, 2, 3]
    assert payload["rejected"][0]["check"] == {
        "code": "quantity_outside_citations", "unsupported_quantities": ["125"],
        "checked_refs": bad_quantity["evidence_refs"],
    }
    assert payload["rejected"][1]["check"]["code"] == "judgment_needs_explicit_voice"
    assert "My priority is" in payload["rejected"][1]["check"]["requirement"]
    audit = outcome.player_text_audit
    assert [row["status"] for row in audit["sentences"]] == ["shown", "revised", "suppressed", "suppressed"]
    assert [row["suppression_reason"] for row in audit["sentences"][2:]] == [
        "quantity_outside_citations", "unknown_evidence_reference"]
    assert audit["omissions"]["count"] == 2
    assert outcome.player_message == original["text"] + " " + repaired_fact["text"] + "\n\n" + audit["omissions"]["notice"]


def item(text, kind, *domains, book=None):
    book = book or LeaderChatEvidence(saved(), rules(), "", [])
    refs = [ref for ref, value in book.rows.items() if value.domain in domains]
    return {"text": text, "kind": kind, "evidence_refs": refs}


def test_leader_chat_numbers_require_local_evidence_and_allow_normal_rounding():
    book = LeaderChatEvidence(saved(), rules(), "", [])
    assert not book.check(item("太阳的记录战力约为123.14。", "fact", "fleet", book=book))
    assert book.check(item("太阳的记录战力约为123.15。", "fact", "fleet", book=book)) == "quantity_outside_citations"
    assert book.check(item("太阳的记录战力约为123.14。", "fact", "resource", book=book)) == "name_outside_citations"
    assert book.check(item("消费品净减少0.74。", "fact", "resource", book=book)) is None
    assert book.check(item("消费品持续下降。", "fact", "resource", book=book)) == "single_snapshot_is_not_trend_evidence"


def test_leader_chat_allows_scoped_opinion_instead_of_certifying_safety():
    book = LeaderChatEvidence(saved(), rules(), "", [])
    bounded = "按目前可见的记录，我的判断是没有紧迫威胁，仍看不到对手的兵力。"
    assert book.check(item(bounded, "judgment", "fleet", "coverage", book=book)) is None
    assert book.check(item(bounded, "fact", "fleet", "coverage", book=book)) == "judgment_needs_observed_scope_and_limit"
    assert book.check(item("星系编号 217 已确认。", "fact", "fleet", book=book)) == "internal_key_or_reference_in_text"
    assert book.check(item("矿物的净额最低。", "fact", "resource", "budget_scope", book=book)) == "incomparable_resource_units"


def test_leader_chat_pinned_query_reuses_economic_tool_without_action_surface():
    from iag.harness.tests.test_economic_query import Provider
    from iag.harness.tools import LazyToolRegistry

    obs = saved()
    book = LeaderChatEvidence(obs, rules(), "", [], registry=LazyToolRegistry(Provider()))
    read = {"name": QUERY, "arguments": {"queries": [
        {"dataset": "empire_resources", "select": ["resource", "monthly_balance"]}
    ]}}
    denied = {"name": QUERY, "arguments": {**read["arguments"], "snapshot_id": "not-this-save"}}
    receipts = book.run_queries([denied, read, {"name": "move_fleet", "arguments": {}}])
    assert list(receipts)[0] == "rejected_1"
    assert "Snapshot mismatch" in receipts["rejected_1"]["reason"]
    [ref] = [ref for ref in receipts if ref.startswith("S")]
    assert receipts[ref]["snapshot_id"] == "frozen-save"
    assert book.rows[ref].domain == "scoped_economy_query"


def test_leader_chat_bad_wire_line_preserves_other_complete_records():
    honest = '{"text":"What we can see is limited.","kind":"unknown","evidence_refs":["S2"]}'
    draft = decode_draft(honest + '\n{"text":broken]}\n' + honest + '\n{"direction":null,"queries":[]}')
    assert len(draft["sentences"]) == 2 and draft["queries"] == []
    audit = decode_review('{"index":0,"action":"keep"}\n{"index":1,"sentence":bad}\n{"confirm_direction":false}')
    assert list(audit["verdicts"]) == ["0"] and audit["confirm_direction"] is False


def test_fleet_counts_cannot_be_reused_as_hyperlane_distances():
    book = LeaderChatEvidence(saved(), rules(), "", [])
    assert book.check(item("太阳距前沿一跳。", "fact", "fleet_scope", "fleet", book=book)) == "hop_count_requires_a_route"


def test_opinion_marker_does_not_make_cross_resource_rank_evidence():
    book = LeaderChatEvidence(saved("en"), rules(), "", [])
    claim = item("I think Consumer Goods have the thinnest margins.", "judgment", "budget_scope", book=book)
    assert book.check(claim) == "incomparable_resource_units"
    proposal = item("未来五年，我建议优先复查赤字。", "proposal", book=book)
    assert book.check(proposal) is None


@pytest.mark.parametrize("text", [
    "My priority is to improve home defense.",
    "My strategic direction is to improve home defense.",
    "I judge home defense to be the immediate concern.",
    "I assess home defense as our strategic concern.",
    "I intend to strengthen home defense.",
    "Military's priority is to improve home defense.",
])
def test_plain_priority_language_signals_judgment_without_excusing_numbers(text):
    book = LeaderChatEvidence(saved("en"), rules(), "", [])
    scope = item(text, "judgment", "fleet", book=book)
    assert book.check(scope) is None
    assert book.check({**scope, "text": scope["text"] + " Sol's fleet power is 999."}) == "quantity_outside_citations"


def test_quantified_sentence_cannot_use_row_added_after_first_packet():
    book = LeaderChatEvidence(saved("en"), rules(), "", [])
    first = book.packet()
    ref = book._add("scoped_economy_query", {"value": 76})
    numeric_fact = {"text": "The recorded value is 76.", "kind": "fact", "evidence_refs": [ref]}
    assert book.check(numeric_fact) is None
    assert book.check_issue(numeric_fact, first_refs=first) == {
        "code": "quantity_requires_first_packet_citations", "later_refs": [ref]}
    qualitative = {**numeric_fact, "text": "A value was recorded."}
    assert book.check_issue(qualitative, first_refs=first) is None
    assert book.check_issue(qualitative, first_refs=first, first_only=True) == {
        "code": "reference_outside_first_packet", "later_refs": [ref]}


def test_all_resources_need_observed_balances_with_the_claimed_sign():
    obs = saved("en")
    country = obs.state["domains"]["economy"]["country"]
    country["monthly_balance"]["consumer_goods"] = 10
    country["stockpile"]["sr_living_metal"] = 15
    positive = "All three tracked resources run positive monthly balances."
    nonnegative = "All three tracked resource balances are nonnegative."

    def check(text):
        book = LeaderChatEvidence(obs, rules(), "", [])
        return book.check(item(text, "fact", "budget_scope", book=book))

    assert check(positive) == "budget_balance_scope_not_supported"
    assert check(nonnegative) == "budget_balance_scope_not_supported"
    assert check("The budget records zero observed negative balances across the tracked resources.") is None
    country["monthly_balance"]["sr_living_metal"] = 0
    assert check(positive) == "budget_balance_scope_not_supported"
    assert check(nonnegative) is None
    country["monthly_balance"]["sr_living_metal"] = 1
    assert check(positive) is None


def test_fleet_locations_distinguish_the_total_from_sampled_groups_and_unknowns():
    obs = saved("en")
    fleets = obs.state["domains"]["military"]["fleets"]
    fleets.extend([{**fleets[0], "fleet_id": 80}, {**fleets[0], "fleet_id": 90, "movement": {}}])
    book = LeaderChatEvidence(obs, rules(), "", [])
    assert book.check(item("2 of 3 mobile fleets have known locations.", "fact", "fleet_scope", book=book)) is None
    incorrect_total = item("Only 1 of 3 mobile fleets has a known location.", "judgment", "fleet_scope", book=book)
    incorrect_total["text"] = "My priority is home defense because only 1 of 3 mobile fleets has a known location."
    assert book.check(incorrect_total) == "fleet_location_count_outside_citations"
    assert book.check(item("The rest of the fleet is dispersed across 3 observed systems.",
                           "fact", "fleet_scope", book=book)) == "fleet_remainder_system_count_not_in_scope"
    assert book.check(item("2 of 3 mobile fleets are concentrated at Sol.", "fact", "fleet_scope", book=book)) is None
    assert book.check(item("3 mobile fleets are concentrated at Sol.", "fact", "fleet_scope",
                           book=book)) == "fleet_group_count_outside_citations"


def test_contact_overlap_requires_the_jointly_observed_count():
    obs = saved("en")
    obs.state["domains"]["diplomacy"]["contacts"] = [
        {"country_id": 1, "borders": True, "closed_borders": True},
        {"country_id": 2, "borders": False, "closed_borders": True},
        {"country_id": 3, "borders": True, "closed_borders": False},
    ]
    strategic = {"domains": {"diplomacy": {"recorded_contacts": 3, "recorded_closed_borders": 2,
                                          "observed_contact_flags": {"borders": 2}}}}
    book = LeaderChatEvidence(obs, rules(), "", [], strategic=strategic)
    unsupported = item("There are 2 recorded closed borders among the 2 contacts sharing borders.",
                       "fact", "diplomatic_overview", book=book)
    assert book.check(unsupported) == "contact_overlap_outside_citations"
    supported = {**unsupported, "text": "There is 1 recorded closed border among the 2 contacts sharing borders."}
    assert book.check(supported) is None


def test_numbered_colony_name_does_not_require_citing_the_shorter_neighbor():
    obs = saved("en")
    obs.state["domains"]["economy"]["planets"] = [
        {"colony_id": 7, "saved_name": {"key": "科研-I", "literal": True}, "metrics": {"stability": 50}},
        {"colony_id": 8, "saved_name": {"key": "科研-II", "literal": True}, "metrics": {"stability": 37}},
    ]
    book = LeaderChatEvidence(obs, rules(), "", [])
    refs = {row.values["name"]: ref for ref, row in book.rows.items() if row.domain == "colony"}
    fact = {"text": "科研-II记录的稳定度为37。", "kind": "fact", "evidence_refs": [refs["科研-II"]]}
    assert book.check(fact) is None
    assert book.check({**fact, "evidence_refs": [refs["科研-I"]]}) == "name_outside_citations"

@pytest.mark.parametrize(("language", "contrast", "plain"), [
    ("zh-CN", "不过，首都有一座星港。", "首都有一座星港。"),
    ("zh-CN", "但是，首都有一座星港。", "首都有一座星港。"),
    ("en", "However, the capital has a starport.", "The capital has a starport."),
    ("en", "But the capital has a starport.", "The capital has a starport."),
])
def test_removed_sentence_does_not_leave_an_orphaned_contrast(language, contrast, plain):
    names = LeaderChatEvidence(saved(language), rules(), "", []).names
    approved = [(1, {"text": contrast})]
    assert render_reviewed_chat(names, approved, [{"index": 0, "status": "suppressed"}]) == plain
    assert render_reviewed_chat(names, approved, []) == contrast


@pytest.mark.parametrize(("language", "sentences", "expected"), [
    ("zh-CN", ("不过，这份存档只记录当前情况。", "以上只是根据目前的存档。"),
     "根据目前的观测，我还看不到足够的信息来回答这个问题。"),
    ("en", ("However, this is only a snapshot.", "As a reminder, observations are limited."),
     "I can't see enough in the current observation to answer that question."),
])
def test_caveat_only_remainder_becomes_explicit_unknown(language, sentences, expected):
    names = LeaderChatEvidence(saved(language), rules(), "", []).names
    approved = [(i, {"text": text, "kind": "unknown"}) for i, text in enumerate(sentences, 1)]
    assert render_reviewed_chat(names, approved, [{"index": 0, "status": "suppressed"}]) == expected


def test_specific_unknown_survives_remaining_sentence_cleanup():
    names = LeaderChatEvidence(saved(), rules(), "", []).names
    approved = [(1, {"text": "不过，存档没有格莱兰联盟首都的失业数据。", "kind": "unknown"})]
    assert render_reviewed_chat(names, approved, [{"index": 0, "status": "suppressed"}]) == (
        "存档没有格莱兰联盟首都的失业数据。")
