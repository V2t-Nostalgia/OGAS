"""Selected-country governance facts, composed from own existing save extractors."""
from __future__ import annotations

from copy import deepcopy
from decimal import Decimal, InvalidOperation

from iag.stellaris.game_knowledge import parse_clausewitz
from iag.stellaris.state.department_action_facts import country_actions, record_id
from iag.stellaris.state.empire_profiles import leader_roster
from iag.stellaris.state.saved_names import leader_name
from iag.stellaris.state.leader_actions import owned_leaders, scoped_leaders
from iag.stellaris.execution.governance_local_t378_actions import owned_sectors, colony
from iag.stellaris.execution.player_science_actions import (
    project_fleet, _project_rows, _project_research_positions, _surveyed_by_owner,
)
from iag.stellaris.execution.player_fleet_actions import _fleet_orders
from iag.stellaris.execution.empire_governance_t378 import _agenda
from iag.stellaris.state.department_action_facts import owned_department_fleet
from iag.stellaris.state.fleet_profiles import optional_section
from iag.stellaris.state.research_profiles import _queue_records, _queue_item

PARITY = {
    "government": ["stellaris_get_government", "stellaris_get_civics"],
    "agenda": ["stellaris_get_government"],
    "traditions": ["stellaris_get_traditions"],
    "edicts": ["stellaris_get_edicts"],
    "sectors": ["stellaris_get_sectors", "stellaris_get_outliner"],
    "leaders": ["stellaris_get_leaders"],
    "situation_log": ["stellaris_get_situation_log"],
}


def one(entries, key, default=None):
    values = [value for name, value in entries if name == key]
    if len(values) > 1:
        raise ValueError("ambiguous_governance_field:" + key)
    return values[0] if values else default


def block(value):
    return value if isinstance(value, list) else []


def text(value):
    return value if isinstance(value, str) else None


def number(value):
    if not isinstance(value, str):
        return None
    try:
        parsed = Decimal(value)
    except InvalidOperation:
        return None
    return str(parsed) if parsed.is_finite() else None


def keys(value):
    return [v for k, v in value if k == "__value__" and isinstance(v, str)] \
        if isinstance(value, list) else None


def sector_rows(index, owner, sectors):
    colonies = {}
    for identity in index.optional_numeric_map("colony"):
        row = colony(index, owner, identity)
        if row is not None:
            colonies[identity] = row
    for identity, row in sorted(sectors.items()):
        members = [{"colony_id": cid, "planet_id": c["planet_id"]}
            for cid, c in sorted(colonies.items()) if c["sector_id"] == identity
            and c["system_id"] in row["systems"]]
        # System lists can include foreign systems in a stale saved membership.
        # Only member systems established by owned reciprocal colony joins leave here.
        yield identity, {
            "sector_id": identity, "auto_expand": row["auto_expand"],
            "member_colonies": members,
            "capital_colony_id": row["capital"] if row["capital"] in colonies else None,
        }


def governance_observations(index, owner, *, game_date, snapshot_id,
                            localization=None, catalog=None, source="save"):
    """No live queries, inferred availability, raw saves, or foreign entity rows."""
    if type(owner) is not int or not 0 <= owner < 0xFFFFFFFF or not snapshot_id:
        raise ValueError("selected_country_and_snapshot_required")
    raw = index.numeric_map("country").get(owner)
    if not raw:
        raise ValueError("selected_country_missing")
    country = index.country_entries(owner)
    government = block(one(country, "government"))
    actions = country_actions(raw, entries=country)
    saved_agenda = _agenda(index, owner, include_cooldowns=True)
    records = []

    def add(family, kind, identity, details, path, *, status="observed"):
        records.append({"kind": kind, "identity": str(identity),
            "country_id": str(owner), "details": details,
            "current_engine": {"cost": None, "time": None, "eligibility": None,
                               "status": "current_engine_observation_required"},
            "provenance": {"source": source, "snapshot_id": snapshot_id,
                "game_date": game_date, "country_id": str(owner), "path": path,
                "status": status, "parity_gaps": PARITY[family]}})

    country_path = f"country/{owner}"
    add("government", "government", owner, {
        "authority_key": text(one(government, "authority")),
        "civic_keys": keys(one(government, "civics")),
        "government_key": text(one(government, "type")),
        "origin_key": text(one(government, "origin")),
        "reform_cost": None, "reform_cooldown": None,
    }, country_path + "/government")
    add("agenda", "agenda", owner, {
        "selected_key": saved_agenda["agenda_key"] if saved_agenda else None,
        "recorded_cooldowns": saved_agenda["cooldowns"] if saved_agenda else None,
        "progress_recorded": number(one(government, "council_agenda_progress")),
        "remaining_days": None, "available_agendas": None,
    }, country_path + "/government/council_agenda")
    add("traditions", "tradition_adoptions", owner, {
        "tree_keys": sorted(actions["tradition_categories"])
            if one(country, "tradition_categories") is not None else None,
        "adopted_keys": sorted(actions["traditions"])
            if one(country, "traditions") is not None else None,
        "current_total_cost": None, "available_choices": None,
    }, country_path + "/traditions")
    add("edicts", "edict_state", owner, {
        "active": [{"key": key, "start_date": start} for key, start in sorted(actions["edicts"].items())]
            if one(country, "edicts") is not None else None,
        "fund_recorded": number(one(country, "edict_fund")),
        "fund_usage_recorded": number(one(country, "edict_fund_usage")),
        "current_upkeep": None, "eligible_edicts": None,
    }, country_path + "/edicts", status="observed_when_present")

    sectors = owned_sectors(index, owner)
    for identity, details in sector_rows(index, owner, sectors):
        add("sectors", "sector", identity, details,
            f"sectors/{identity} + owned reciprocal colony/planet/system joins")
    add("sectors", "sector_catalog_status", owner, {
        "observed_count": len(sectors),
        "owned_collection_recorded": one(country, "sectors") is not None,
    }, country_path + "/sectors/owned")

    roster = {r["leader_id"]: r for r in leader_roster(index, owner, localization or {})["leaders"]}
    owned = owned_leaders(index, owner)
    for identity, leader_raw in sorted(scoped_leaders(index, owner).items()):
        fields = parse_clausewitz(leader_raw, preserve_anonymous=True)
        hired = identity in owned
        # An unhired scoped leader is not necessarily a recruitment card.
        if not hired and one(fields, "recruitment_date") != "0.01.01":
            continue
        summary = roster.get(identity) or leader_name(leader_raw, identity, localization or {})
        add("leaders", "leader", identity, {
            "leader_id": identity, "membership": "owned" if hired else "saved_recruitment_pool",
            "class": text(one(fields, "class")), "tier": text(one(fields, "tier")),
            "level_recorded": number(one(fields, "level")),
            "experience_recorded": number(one(fields, "experience")),
            "trait_keys": [v for k, v in fields if k == "traits" and isinstance(v, str)],
            "name": summary.get("name"), "recruitment_date": text(one(fields, "recruitment_date")),
            "available_trait_options": None,
            "available_trait_upgrade_options": None,
            "trait_options_status": "current_engine_options_not_observed",
            "recruitment_cost": None, "can_recruit": None,
        }, f"leaders/{identity} + {country_path}/owned_leaders")

    orders = []
    for fid, fleet_raw in index.optional_numeric_map("fleet").items():
        if not fleet_raw or owned_department_fleet(index, owner, fid) is None:
            continue
        for order in _fleet_orders(fleet_raw):
            if order["token"] in {"research_anomaly_order", "collect_data_fleet_order"}:
                orders.append((fid, order))
    for pid, planet_raw in sorted(index.planets().items()):
        if not planet_raw or not _surveyed_by_owner(planet_raw, owner):
            continue
        fields = parse_clausewitz(planet_raw, preserve_anonymous=True)
        recorded_owner = record_id(one(fields, "owner"))
        anomaly = text(one(fields, "anomaly"))
        if not anomaly or recorded_owner not in (None, owner):
            continue
        matching = [{"fleet_id": fid, "order_id": order.get("order_id"),
                     "progress_recorded": number(order["fields"].get("progress")),
                     "progress_unit": "raw_saved_progress_not_percentage"}
                    for fid, order in orders if order["token"] == "research_anomaly_order"
                    and record_id(order["fields"].get("planet")) == pid]
        add("situation_log", "anomaly", pid, {
            "planet_id": pid, "anomaly_key": anomaly, "recorded_orders": matching,
            "work_recorded": None,
            "remaining_days_recorded": None,
        }, f"planets/planet/{pid}/anomaly + selected-country survey")
    positions = _project_research_positions(index, owner)
    tech_status = optional_section(raw, "tech_status")
    queue_progress = {}
    for area in ("physics", "society", "engineering"):
        queue = optional_section(tech_status, area + "_queue")
        for position, entry in enumerate(_queue_records(queue)):
            item = _queue_item(entry)
            project_id = item["special_project_id"]
            if project_id is not None:
                queue_progress.setdefault(project_id, []).append({
                    "area": area, "position": position,
                    "progress_recorded": item["progress"],
                    "progress_unit": item["progress_unit"]})
    for identity, project in sorted(_project_rows(index, owner).items()):
        # Scope objects may be foreign; publish only selected-country project identity.
        add("situation_log", "special_project", identity, {
            "special_project_id": identity, "project_key": project["type"],
            "status": project.get("status"), "affected_ship": project_fleet(index, owner, project),
            "timeout_days_left_recorded": project["days_left"],
            "estimated_completion_days": None,
            "research_queue_progress": deepcopy(queue_progress.get(identity, [])),
            "recorded_ship_orders": [
                {"fleet_id": fid, "order_id": order.get("order_id"),
                 "progress_recorded": number(order["fields"].get("progress")),
                 "progress_unit": "raw_saved_progress_not_percentage"}
                for fid, order in orders if order["token"] == "collect_data_fleet_order"
                and record_id(order["fields"].get("special_project")) == identity],
            "work_recorded": None,
            "research_queue_positions": deepcopy(positions.get(identity, [])),
        }, country_path + "/events/special_project")
    add("situation_log", "situation_log_status", owner, {
        "anomaly_scope": "selected-country surveyed planets without foreign owner",
        "project_scope": "selected-country recorded projects",
        "work_and_time_status": "only_explicit_saved_fields_otherwise_unknown",
    }, country_path + "/events + selected-country survey")
    catalog_data = deepcopy(catalog) if catalog is not None else {
        "status": "unavailable", "definitions": [], "current_eligibility": None}
    catalog_data.pop("source_hashes", None)
    add("government", "definition_catalog_status", owner, {
        key: deepcopy(value) for key, value in catalog_data.items() if key != "definitions"
    }, "rules catalog projection", status="catalog_provenance")
    for definition in catalog_data.pop("definitions", []):
        kind = definition["kind"]
        family = {"authority": "government", "civic": "government", "agenda": "agenda",
                  "tradition_tree": "traditions", "tradition": "traditions",
                  "edict": "edicts", "leader_trait": "leaders"}[kind]
        details = {k: v for k, v in definition.items() if k not in {"kind", "key", "provenance"}}
        selected_lists = {"civic": keys(one(government, "civics")),
                          "tradition_tree": sorted(actions["tradition_categories"])
                              if one(country, "tradition_categories") is not None else None,
                          "edict": list(actions["edicts"]) if one(country, "edicts") is not None else None}
        if kind in selected_lists:
            selected = selected_lists[kind]
            details["recorded_selected"] = definition["key"] in selected if selected is not None else None
        if kind == "tradition_tree":
            children = definition.get("tradition_keys")
            details["recorded_adopted_tradition_keys"] = (
                [key for key in children if key in actions["traditions"]]
                if children is not None and one(country, "traditions") is not None else None)
        add(family, kind + "_definition", definition["key"], details,
            definition["provenance"]["relative_path"],
            status="definition_and_selected_save" if kind in selected_lists else "definition_only")
        records[-1]["provenance"].update(definition["provenance"])
    return {"schema": "ogas.governance_observations.v1", "country_id": str(owner),
            "snapshot_id": snapshot_id, "game_date": game_date,
            "records": records, "catalog": catalog_data}
