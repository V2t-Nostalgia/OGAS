"""The leader receives scoped facts and reports in a size-bounded projection."""

from copy import deepcopy
import json

import pytest

from iag.harness.context_policy import leader_department_reports, leader_observation
from iag.harness.leader_chat import LeaderChatEvidence
from iag.harness.tests.test_leader_reply import rules, saved


def test_strategic_projection_compares_observed_endpoints_and_keeps_unknowns():
    earlier = saved("en").state
    current = deepcopy(earlier)
    current["domains"]["economy"]["country"]["monthly_balance"]["minerals"] = 25
    current["domains"]["economy"]["planets"].append({"colony_id": 52, "metrics": {"stability": 36, "free_amenities_raw": -2}})
    current["domains"]["diplomacy"]["active_war_ids"] = []
    current["player_events"] = {"scheduled": {"observed_count": 0}, "delayed": {"observed_count": 3},
                                "awaiting_player": None, "availability_source": "current_runtime_query_required"}
    baseline = {"game_date": "2260.1.1", "state": earlier}

    view = leader_observation(current, baseline=baseline, game_date="2260.02.01")

    assert view["domains"]["economy"]["colony_conditions"]["low_stability"] == {
        "observed_colonies": 1, "matching_colonies": 1, "threshold": 50,
    }
    assert view["domains"]["economy"]["colony_conditions"]["low_stability_and_amenities_shortfall"] == {
        "observed_colonies": 1, "matching_colonies": 1,
    }
    assert view["decision_records"]["save_record_counts"]["delayed"] == 3
    assert "current runtime query is required" in view["decision_records"]["awaiting_player"]
    assert view["domains"]["military"]["controllable_mobile_fleets"] == 1
    assert view["domains"]["military"]["current_sensor_contacts"].startswith("Unknown:")
    assert view["domains"]["diplomacy"]["active_wars"] == 0
    assert view["endpoint_changes"]["differences"] == {
        "monthly_balance": {"minerals": -15}, "colonies": {"recorded_colonies": 1},
    }
    assert "planets" not in view["domains"]["economy"] and "fleets" not in view["domains"]["military"]
    assert len(current["domains"]["economy"]["planets"]) == 2
    assert "endpoint_changes" not in leader_observation(
        current, baseline=baseline, game_date="2260.02.01", invalidated=True,
    )


@pytest.mark.parametrize("count", [12, 24])
def test_chat_keeps_counts_and_bounded_evidence_for_a_named_contact(count):
    observation = saved("en")
    observation.state["domains"]["diplomacy"]["contacts"] = [
        {"country_id": index, "name": f"Recorded Contact {index}"} for index in range(count)
    ]
    report = {"economy": {"status": "active", "recorded_intent_states": {"verified": 1}}}
    chat = LeaderChatEvidence(observation, rules(), f"What is known about Recorded Contact {count - 1}?",
                              [], department_reports=report)
    packet = chat.packet()
    contacts = [row["data"]["name"] for row in packet.values() if row["domain"] == "contact"]

    assert len(contacts) == 7
    assert f"Recorded Contact {count - 1}" in contacts
    scope = next(row["data"] for row in packet.values() if row["domain"] == "contact_scope")
    assert scope["records"] == count
    reports = next(row["data"] for row in packet.values() if row["domain"] == "department_reports")
    assert reports == report


def test_department_reports_keep_plan_summary_and_recorded_outcomes_separate():
    plans = [{"plan_id": "current", "role": "economy", "status": "active",
              "plan": {"title": "Grow reserves", "objective": "Reduce deficit", "tasks": [{"arguments": {"id": 42}}]}}]
    intents = [{"role": "economy", "plan_id": "current", "state": "accepted"},
               {"role": "economy", "plan_id": "current", "state": "verified"},
               {"role": "economy", "plan_id": "earlier", "state": "verified"}]
    assert leader_department_reports(plans, intents) == {
        "economy": {"status": "active", "plan": {"title": "Grow reserves", "objective": "Reduce deficit"},
                    "recorded_intent_states": {"accepted": 1, "verified": 1}},
    }


def test_leader_projection_explains_unknowns_without_replacing_observed_absence():
    observation = saved("en")
    state = observation.state
    domains = state["domains"]
    domains["military"]["attack_target_summary"] = {"current_sensor_contacts": 0}
    domains["military"]["fleets"][0]["movement"] = {"current_system_id": 1000000}
    domains["diplomacy"]["contacts"][0].update(hostile=False, name=None)
    domains["diplomacy"]["agreement_evidence"] = {"value": None, "source": "/domains/diplomacy/agreement_evidence"}
    domains["research"] = {"fields": {"physics": {"slot_status": "empty"}, "society": {"slot_status": None}}}
    state["player_events"] = {"scheduled": {"observed_count": 0}, "awaiting_player": None}
    view = leader_observation(state, baseline={}, game_date=observation.game_date)
    book = LeaderChatEvidence(observation, rules(), "Plan for the next four years.", [], strategic=view)
    packet = book.packet()
    encoded = json.dumps({"periodic": view, "manual": packet})
    assert "null" not in encoded
    assert "current runtime query is required" in encoded
    assert view["domains"]["military"]["current_sensor_contacts"] == 0
    scope = next(row["data"] for row in packet.values() if row["domain"] == "fleet_scope")
    fleet = next(row["data"] for row in packet.values() if row["domain"] == "fleet")
    assert scope["locations_unknown"] == view["domains"]["military"]["fleet_locations_unknown"] == 0
    assert scope["other_located_fleets"] == 1
    assert "no matching system row" in fleet["system"]
    assert view["domains"]["diplomacy"]["salient_contacts"][0]["hostile"] is False
    assert view["decision_records"]["save_record_counts"]["scheduled"] == 0
    assert view["domains"]["research"]["physics"]["current"].startswith("No current project:")
    assert view["domains"]["research"]["society"]["current"].startswith("Unknown:")
    assert state["player_events"]["awaiting_player"] is None


def test_representative_evidence_keeps_urgent_cases_when_saved_order_changes():
    observation = saved("en")
    domains = observation.state["domains"]
    economy, military, diplomacy = (domains[domain] for domain in ("economy", "military", "diplomacy"))
    economy["planets"] = [{
        "colony_id": i, "saved_name": {"key": f"Colony {i}", "literal": True},
        "metrics": {"stability": 20 if i == 9 else 80, "resource_profit": {"minerals": -200 if i == 8 else -1}},
    } for i in range(1, 10)]
    military["fleets"] = [{
        "fleet_id": i, "ship_class": "shipclass_military", "player_controllable": True,
        "stationary_installation": False, "saved_name": {"key": f"Fleet {i}", "literal": True},
        "military_power": 1000 if i == 9 else 10, "needs_repair": i == 8,
    } for i in range(1, 10)]
    diplomacy["contacts"] = [{"country_id": i, "name": f"Contact {i}", "observed_war_opponent": i == 9,
                              "hostile": i == 8, "borders": i == 7} for i in range(1, 10)]

    def packet():
        strategic = leader_observation(observation.state, baseline={}, game_date=observation.game_date)
        return LeaderChatEvidence(observation, rules(), "", [], strategic=strategic).packet()

    first = packet()
    for rows in (economy["planets"], military["fleets"], diplomacy["contacts"]):
        rows.reverse()
    assert json.dumps(packet()) == json.dumps(first)
    names = {domain: {row["data"]["name"] for row in first.values() if row["domain"] == domain}
             for domain in ("colony", "fleet", "contact")}
    assert {"Colony 8", "Colony 9"} <= names["colony"]
    assert {"Fleet 8", "Fleet 9"} <= names["fleet"]
    assert {"Contact 7", "Contact 8", "Contact 9"} <= names["contact"]
    assert all(len(sample) == 7 for sample in names.values())
