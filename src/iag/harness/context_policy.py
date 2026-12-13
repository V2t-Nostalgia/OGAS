"""Product defaults for observation, model budgets and read-only tools."""

from collections import Counter
from dataclasses import replace
from math import fsum

from .calendar import GameDate
from .economic_observation import number

PRODUCT_CONTEXT_DEFAULTS = {
    "department_max_model_requests": 6,
    "department_max_model_tokens": 150_000,
    "context_rebase_max_delta_chars": 40_000,
    "economic_observation_mode": "evidence_summary",
    "military_observation_mode": "strategic",
    "compact_semantic_evidence": False,
    "max_tool_schemas": 8,
    "query_timeout_seconds": 1.0,
    "query_memory_bytes": 32_000_000,
    "query_max_suspensions": 32,
    "query_max_output_chars": 16_000,
}

EXPANDED_QUERY_OUTPUT = {"query_max_output_chars": 65_536}
COMPACT_ECONOMIC_EVIDENCE = {"compact_semantic_evidence": True}

_LEADER_SAMPLE_LIMIT = 6
_LEADER_CHAT_DETAILS = {
    "colony": 7, "fleet": 7, "system": 3, "owned_starbase": 3,
    "saved_hyperlane_route": 3, "contact": 7,
}
_CONTACT_FLAGS = ("observed_war_opponent", "hostile", "borders", "commercial_pact", "research_agreement")


def leader_evidence_view(value):
    """Render unknown observation values without changing typed source evidence."""
    if value is None:
        return "Unknown: not recorded in this observation."
    if isinstance(value, dict):
        return {key: leader_evidence_view(value[key]) for key in sorted(value)}
    if isinstance(value, (list, tuple)):
        return [leader_evidence_view(item) for item in value]
    return value


def leader_colony_conditions(planets):
    if not isinstance(planets, list):
        return None
    summary = {"recorded_colonies": len(planets)}
    for name, field, threshold, below in (
        ("low_stability", "stability", 50, True),
        ("high_crime", "crime", 30, False),
        ("housing_shortfall", "free_housing_raw", 0, True),
        ("amenities_shortfall", "free_amenities_raw", 0, True),
    ):
        values = [row.get("metrics", {}).get(field) for row in planets]
        known = [value for value in values if number(value)]
        summary[name] = {
            "observed_colonies": len(known),
            "matching_colonies": sum(value < threshold if below else value > threshold for value in known),
            "threshold": threshold,
        }
    conditions = [(row.get("metrics", {}).get("stability"), row.get("metrics", {}).get("free_amenities_raw"))
                  for row in planets]
    observed_pairs = [(stability, amenities) for stability, amenities in conditions
                      if number(stability) and number(amenities)]
    summary["low_stability_and_amenities_shortfall"] = {
        "observed_colonies": len(observed_pairs),
        "matching_colonies": sum(stability < 50 and amenities < 0 for stability, amenities in observed_pairs),
    }
    for key in ("unemployed_raw", "free_workforce_raw"):
        observed = [row.get("metrics", {}).get(key) for row in planets]
        known = [value for value in observed if number(value)]
        summary[key] = {"observed_colonies": len(known),
                        "colonies_with_positive_value": sum(value > 0 for value in known)}
    queues = [(row.get("construction") or {}).get("queue_depth") for row in planets]
    summary["construction"] = {
        "observed_queues": sum(number(value) for value in queues),
        "nonempty_queues": sum(number(value) and value > 0 for value in queues),
    }
    return summary


def _contact_priority(row):
    return (row.get("observed_war_opponent") is True, row.get("hostile") is True,
            row.get("borders") is True, row.get("commercial_pact") is True or row.get("research_agreement") is True)


def _economy(raw):
    country = raw.get("country", {})
    return {
        "country": {key: country[key] for key in ("stockpile", "monthly_balance") if isinstance(country.get(key), dict)},
        "colony_conditions": leader_colony_conditions(raw.get("planets")),
    }


def _military(raw):
    fleets, systems = raw.get("fleets"), raw.get("systems")
    summary = {
        "controllable_mobile_fleets": None,
        "recorded_systems": len(systems) if isinstance(systems, list) else None,
        "current_sensor_contacts": (raw.get("attack_target_summary") or {}).get("current_sensor_contacts"),
    }
    if isinstance(systems, list):
        summary["observed_owned_systems"] = sum(row.get("owned_by_owner") is True for row in systems)
    if isinstance(starbases := raw.get("owned_starbases"), list):
        summary["observed_upgraded_starbases"] = sum(row.get("level") not in (None, "starbase_level_outpost")
                                                   for row in starbases)
    if isinstance(fleets, list):
        mobile = [row for row in fleets if row.get("ship_class") == "shipclass_military"
                  and row.get("player_controllable") is True and row.get("stationary_installation") is False]
        groups = Counter(row.get("movement", {}).get("current_system_id") for row in mobile)
        unlocated = groups.pop(None, 0)
        observed_power = {}
        for row in mobile:
            location = row.get("movement", {}).get("current_system_id")
            if location is not None and number(power := row.get("military_power")):
                observed_power.setdefault(location, []).append(power)
        power_by_system = {location: fsum(values) for location, values in observed_power.items()}
        locations = sorted(groups, key=lambda loc: (-power_by_system.get(loc, 0), -groups[loc], loc))[:_LEADER_SAMPLE_LIMIT]
        names = {row["system_id"]: row.get("name") for row in systems or []}
        power = [row["military_power"] for row in mobile if number(row.get("military_power"))]
        summary.update(
            controllable_mobile_fleets=len(mobile),
            observed_power_fleets=len(power),
            sum_of_observed_fleet_power=fsum(power) if power else None,
            mobile_fleets_with_durability_evidence=sum(bool(row.get("durability_summary")) for row in mobile),
            mobile_fleets_flagged_for_repair=sum(row.get("needs_repair") is True for row in mobile),
            fleet_locations=[{"system_id": location, "name": names.get(location), "fleet_count": groups[location],
                              "sum_of_observed_power": power_by_system.get(location)} for location in locations],
            other_located_fleets=groups.total() - sum(groups[location] for location in locations),
            fleet_locations_unknown=unlocated,
        )
    return summary


def _diplomacy(raw):
    contacts, wars = raw.get("contacts"), raw.get("active_war_ids")
    summary = {"active_wars": len(wars) if isinstance(wars, list) else None,
               "agreement_evidence": raw.get("agreement_evidence"),
               "recorded_contacts": len(contacts) if isinstance(contacts, list) else None}
    if isinstance(contacts, list):
        ordered_contacts = sorted(contacts, key=lambda row: row["country_id"])
        sample = sorted(ordered_contacts, key=_contact_priority, reverse=True)[:_LEADER_CHAT_DETAILS["contact"]]
        raw_evidence = raw.get("contact_evidence", {})
        contact_evidence = {}
        for row in sample:
            key = str(row.get("country_id"))
            if key in raw_evidence:
                contact_evidence[key] = {
                    kind: {field: sorted(item[field]) if field == "recorded" and isinstance(item[field], list)
                           else item[field] for field in ("value", "source", "recorded") if field in item}
                    for kind, item in raw_evidence[key].items()
                }
        summary.update(
            contact_evidence=contact_evidence,
            observed_contact_flags={flag: sum(row.get(flag) is True for row in contacts) for flag in _CONTACT_FLAGS},
            salient_contacts=[{key: row[key] for key in ("country_id", "name", "closed_borders", "truce_id", *_CONTACT_FLAGS) if key in row}
                              for row in sample],
            marked_hostile_border_contacts=sum(row.get("hostile") is True and row.get("borders") is True
                                               for row in contacts),
            recorded_closed_borders=sum(row.get("closed_borders") is True for row in contacts),
            recorded_truces=sum(row.get("truce_id") is not None for row in contacts),
            contacts_omitted_from_named_sample=len(contacts) - len(sample),
        )
    return summary


def _research(raw):
    return {field: {"status": data.get("slot_status"),
                    "current": "No current project: the saved slot is empty." if data.get("slot_status") == "empty"
                    else (data.get("current") or {}).get("technology_id")}
            for field, data in raw.get("fields", {}).items()
            if field in {"physics", "society", "engineering"}}


_LEADER_DOMAINS = {"economy": _economy, "military": _military, "diplomacy": _diplomacy, "research": _research}


def _differences(current, previous):
    return {key: round(value - previous[key], 6) for key, value in current.items()
            if number(value) and number(previous.get(key)) and value != previous[key]}


def leader_observation(state, *, baseline, game_date, invalidated=False):
    """Summarize the authorized observation at empire scale."""
    domains = state.get("domains", {})
    summary = {name: project(domains[name]) for name, project in _LEADER_DOMAINS.items() if name in domains}
    result = {"source": state.get("source"), "domains": summary}
    events = state.get("player_events") or {}
    awaiting = events.get("awaiting_player")
    result["decision_records"] = {
        "save_record_counts": {key: events.get(key, {}).get("observed_count")
                               for key in ("scheduled", "delayed", "other_player_event_records", "situations")},
        "awaiting_player": awaiting if awaiting is not None else (
            "Unknown: the save does not establish whether a decision awaits the player. "
            "A current runtime query is required."
        ),
        "availability_source": events.get("availability_source"),
    }
    baseline_date = baseline.get("game_date")
    if invalidated or not baseline_date or GameDate.parse(baseline_date) >= GameDate.parse(game_date):
        return leader_evidence_view(result)
    prior = baseline.get("state", {}).get("domains", {})
    current_country = summary.get("economy", {}).get("country", {})
    prior_country = prior.get("economy", {}).get("country", {})
    changes = {key: _differences(current_country.get(key, {}), prior_country.get(key) or {})
               for key in ("stockpile", "monthly_balance")}
    for domain, fields in (
        ("military", ("controllable_mobile_fleets", "observed_upgraded_starbases")),
        ("diplomacy", ("recorded_contacts", "active_wars")),
    ):
        if domain in summary and domain in prior:
            changes[domain] = _differences({key: summary[domain].get(key) for key in fields},
                                          _LEADER_DOMAINS[domain](prior[domain]))
    planets = prior.get("economy", {}).get("planets")
    current = summary.get("economy", {}).get("colony_conditions")
    if isinstance(planets, list) and current is not None:
        changes["colonies"] = _differences(current, {"recorded_colonies": len(planets)})
    if changes := {key: value for key, value in changes.items() if value}:
        result["endpoint_changes"] = {"from_game_date": baseline_date, "to_game_date": game_date,
                                      "differences": changes}
    return leader_evidence_view(result)


def _representative_rows(domain, candidates, limit, question, has_name):
    def named(item):
        row = item[1]
        names = (row.values.get("name"),) if "name" in row.values else row.names[:2]
        return any(name and has_name(question, name) for name in names)

    # Candidates already have a stable order by saved identity, including ties.
    named_rows = [ref for ref, row in candidates if named((ref, row))]
    if domain == "colony":
        def stability(item):
            value = item[1].values["stability"]
            return value if number(value) else float("inf")

        def deficit(item):
            return min((value for value in item[1].values["local_net"].values()
                        if number(value) and value < 0), default=0)

        capitals = [ref for ref, row in candidates if row.values.get("capital") is True]
        by_stability = [ref for ref, row in sorted(candidates, key=stability)]
        by_deficit = [ref for ref, row in sorted(candidates, key=deficit)]
        ranked = capitals + [ref for pair in zip(by_stability, by_deficit) for ref in pair]
    elif domain == "fleet":
        def power(item):
            value = item[1].values["saved_power"]
            return value if number(value) else float("-inf")

        ordered = sorted(candidates, key=power, reverse=True)
        strongest = [ref for ref, row in ordered]
        repair = [ref for ref, row in ordered if row.values.get("needs_repair") is True]
        ranked = [ref for pair in zip(strongest, repair) for ref in pair] + strongest[len(repair):]
    else:
        ranked = [ref for ref, row in sorted(candidates, key=lambda item: _contact_priority(item[1].values),
                                            reverse=True)]
    return list(dict.fromkeys(named_rows + ranked))[:limit]


def leader_chat_excerpt(rows, question, has_name):
    """Keep strategic facts and bounded, question-scoped examples in the cited packet."""
    eligible = set()
    for domain, limit in _LEADER_CHAT_DETAILS.items():
        candidates = [(ref, row) for ref, row in rows.items() if row.domain == domain]
        eligible.update(_representative_rows(domain, candidates, limit, question, has_name))
    excerpt = {}
    for ref, row in rows.items():
        if row.domain in _LEADER_CHAT_DETAILS and ref not in eligible:
            continue
        if row.domain == "colony_scope":
            row = replace(row, values={"owned_colonies": row.values["owned_colonies"]}, names=())
        if row.domain == "system":
            values = row.values
            row = replace(row, values={key: value for key, value in values.items() if key != "known_direct_links"},
                          names=tuple(name for name in row.names if name == values.get("name")))
        if row.domain == "saved_hyperlane_route":
            row = replace(row, values={key: value for key, value in row.values.items() if key != "path"},
                          names=tuple(name for name in row.names if name in (row.values["from"], row.values["to"])))
        if row.domain == "fleet_scope":
            values = row.values
            listed = dict(sorted(values["by_system"].items(), key=lambda item: (-item[1], item[0]))[:_LEADER_SAMPLE_LIMIT])
            located = values["controllable_mobile_military"] - values["locations_unknown"]
            row = replace(row, values={**values, "by_system": listed,
                                       "other_located_fleets": located - sum(listed.values()),
                                       "fleet_refs": [key for key in values["fleet_refs"] if key in eligible]},
                          names=tuple(listed))
        excerpt[ref] = row
    return excerpt


def leader_department_reports(plans, intents):
    """Report the latest stored department plans and their recorded outcomes."""
    outcomes = {}
    for intent in intents:
        outcomes.setdefault((intent["role"], intent["plan_id"]), Counter())[intent["state"]] += 1
    return {
        row["role"]: {
            "plan": {key: row["plan"][key][:600] for key in ("title", "objective", "strategy_summary")
                     if row["plan"].get(key)},
            "status": row["status"],
            "recorded_intent_states": dict(outcomes.get((row["role"], row["plan_id"]), {})),
        }
        for row in plans if row["role"] in {"economy", "military", "diplomacy"}
    }
