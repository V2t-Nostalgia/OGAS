"""Missing actor-local governance facts for the existing pinned observation.

No rule catalog is interpreted as a menu. This supplements existing records;
government/agenda/sector/leader/workforce measurements remain with their own
extractors. Object refs retain every generation bit.
"""
from __future__ import annotations
from copy import deepcopy

from iag.stellaris.execution.blocker_actions import _id, _parse, _refs, _section, _string
from iag.stellaris.execution import council_governance_t378 as council
from iag.stellaris.execution import empire_governance_t378 as empire
from iag.stellaris.execution import empire_remainder_t378 as remainder
from iag.stellaris.execution import governance_local_t378_actions as local
from iag.stellaris.execution import ideology_actions_t378 as ideology
from iag.stellaris.state.governance_observations_t378 import number, text


def _country(index, owner):
    if type(owner) is not int or not 0 <= owner < 0xFFFFFFFF:
        raise ValueError("selected_country_fullref_required")
    raw = index.numeric_map("country").get(owner)
    if not raw:
        raise ValueError("selected_country_missing")
    return _parse(raw)


def _flags(row):
    flags = _section(row, "flags")
    return [{"key": _string(key), "value_recorded": _string(value)}
            for key, value in flags.entries if key is not None and isinstance(value, str)] \
        if flags is not None else []


def additional_records(index, owner, *, game_date, snapshot_id, source="save"):
    """Only facts missing from the current ordinary governance dataset."""
    if not snapshot_id or not game_date:
        raise ValueError("pinned_snapshot_date_required")
    country = _country(index, owner)
    records = []

    def add(kind, identity, details, path, actions):
        records.append({"kind": kind, "identity": str(identity), "country_id": str(owner),
            "details": details,
            "current_engine": {"cost": None, "time": None, "eligibility": None,
                "menu": None, "status": "current_native_evidence_not_in_save"},
            "provenance": {"source": source, "snapshot_id": snapshot_id,
                "game_date": game_date, "country_id": str(owner), "path": path,
                "status": "observed_live_state" if source == "running_game" else "observed_saved_state",
                "action_targets": list(actions)}})

    path = f"country/{owner}"
    positions = council._owned_positions(index, owner)
    government = _section(country, "government")
    unlocked = number(government.one("unlocked_civic_council_slots")) if government else None
    add("council_capacity", owner, {
        "unlocked_civic_slots_recorded": unlocked,
        "owned_position_count": len(positions) if positions is not None else None,
        "vacant_saved_position_ids": [ref for ref, row in (positions or {}).items()
                                      if row["leader_id"] is None] if positions is not None else None,
        "additional_unlock_capacity": None, "offered_position_types": None,
        "capacity_status": "saved_unlocked_count_and_vacancies_only; native_additional_capacity_unknown",
    }, path + "/government + council_positions/council_positions",
        (council.UNLOCK, council.ADD))
    for ref, row in sorted((positions or {}).items()):
        leader = row["leader_id"]
        resolved = council._leader(index, owner, leader) is not None if leader is not None else None
        add("council_position", ref, {"council_position_id": ref, "position_type": row["type"],
            "leader_id": leader if resolved else None, "leader_current_actor_record_resolved": resolved,
            "allowed_current_leader_menu": None}, f"council_positions/council_positions/{ref}"
            + " + " + path + "/government/council_positions", (council.ADD, "assign_council_leader"))

    auto = remainder.measure(remainder.AUTO, {"country_id": owner}, owner, index)
    add("leader_auto_traits", owner, {"enabled": auto["enabled"],
        "field_recorded": country.one("autopick_leader_traits") is not None,
        "saved_default_source": "existing own command/save reader: omitted flag means false",
        "available_trait_pool": None}, path + "/autopick_leader_traits", (remainder.AUTO, council.TRAIT))
    election = remainder._election(country)
    candidate_ids, unresolved = [], 0
    if election is not None:
        for ref in election["candidates"]:
            if council._leader(index, owner, ref) is not None:
                candidate_ids.append(ref)
            else:
                unresolved += 1
    ruler = _id(country.one("ruler"))
    add("election", owner, {
        "election_kind": election["kind"] if election else None,
        "end_recorded": election["end"] if election else None,
        "next_election_recorded": text(_string(country.one("next_election"))),
        "current_ruler_id": ruler if council._leader(index, owner, ruler) is not None else None,
        "chosen_leader_id": election["chosen"] if election and election["chosen"] in candidate_ids else None,
        "candidate_leader_ids": candidate_ids,
        "unresolved_or_nonactor_candidate_count": unresolved,
        "recorded_election_status": "recorded" if election else "no_saved_election",
        "can_start_emergency_election": None,
    }, path + "/{democratic_election,oligarchic_election,ruler,next_election}",
        (remainder.EMERGENCY, remainder.ELECT, remainder.SUPPORT))
    for ref in candidate_ids:
        add("election_candidate", ref, {"leader_id": ref, "election_country_id": owner,
            "support_count_recorded": election["supported"].get(ref, 0),
            "chosen": election["chosen"] == ref,
            "support_cost": None, "can_support": None, "can_elect": None},
            path + "/" + election["kind"] + "/{candidates,supported_leaders,num_supported_times,chosen}",
            (remainder.ELECT, remainder.SUPPORT))

    for ref, raw in sorted(index.optional_numeric_map("pop_factions").items()):
        row = _parse(raw) if raw else None
        if row is None or _id(row.one("country")) != owner:
            continue
        add("pop_faction", ref, {"faction_id": ref, "faction_type": text(_string(row.one("type"))),
            "support_percent_recorded": number(row.one("support_percent")),
            "support_power_recorded": number(row.one("support_power")),
            "approval_recorded": number(row.one("faction_approval")),
            "last_month_pops_recorded": number(row.one("last_month_pops")),
            "flags": _flags(row), "modifier_keys": sorted(remainder._modifiers(row)),
            "available_actions": None, "current_action_menu_status": "native_menu_not_recorded"},
            f"pop_factions/{ref}/country,type,support_percent,support_power,faction_approval,"
            + "last_month_pops,flags,timed_modifier", (remainder.FACTION,))
    # Country modifier/flag effects are action-declared too. Do not infer their
    # meaning from names or turn missing rule keys into a menu.
    add("country_action_state", owner, {"flags": _flags(country),
        "modifier_keys": sorted(remainder._modifiers(country))}, path + "/flags,timed_modifier",
        (remainder.FACTION, ideology.ABANDON, ideology.CANCEL))

    for ref in sorted(empire._situations(index)):
        current = empire._situation(index, owner, ref)
        if current is None:
            continue
        row = _parse(empire._situations(index)[ref])
        add("country_situation", ref, {"situation_id": ref, **current,
            "stage_recorded": text(_string(row.one("stage"))), "progress_recorded": number(row.one("progress")),
            "available_approaches": None}, f"situations/situations/{ref}/country,type,approach",
            (empire.APPROACH,))

    from iag.stellaris.execution.job_governance import measure as job_state
    sectors = local.owned_sectors(index, owner)
    for ref in sorted(index.optional_numeric_map("colony")):
        linked = local.colony(index, owner, ref)
        if linked is None:
            continue
        add("colony_governance_link", ref, {"colony_id": ref, "planet_id": linked["planet_id"],
            "system_id": linked["system_id"],
            "sector_id": linked["sector_id"] if linked["sector_id"] in sectors else None},
            f"colony/{ref}/carrier + reciprocal planet.colony + coordinate.origin -> galactic_object.sector",
            ("create_sector", "add_planet_to_sector", "remove_planet_from_sector", "move_sector_capital"))
        state = job_state(index, owner, ref)
        for job in state["jobs"].values():
            add("job_limits", job["job_id"], {"colony_id": ref, "planet_id": linked["planet_id"],
                "job_id": job["job_id"], "job_type": job["job_type"],
                "workforce_limit": job["workforce_limit"],
                "automated_workforce_limit": job["automated_workforce_limit"],
                "automated_capacity": None}, f"colony/{ref}/pop_jobs -> pop_jobs/{job['job_id']}/planet",
                ("change_job_workforce_limit", "change_job_automated_workforce_limit"))

    # Pending designation belongs to Economy's existing local-governance action.
    # Do not copy country governance into the Military query workspace.
    from iag.stellaris.state.fleet_profiles import current_ship_size_evidence
    ships, designs = index.optional_numeric_map("ships"), index.optional_numeric_map("ship_design")
    from iag.stellaris.state.fleet_profiles import owned_fleet_ids, integer_values
    fleets = index.optional_numeric_map("fleet")
    owned = owned_fleet_ids(index.numeric_map("country")[owner])
    candidates = {ref for fid in owned if (fleet := fleets.get(fid))
                  for ref in integer_values(fleet, "ships")}
    for ref in sorted(candidates.intersection(ships)):
        current = local.ship(index, owner, ref)
        if current is not None and current_ship_size_evidence([ref], ships, designs)["sizes"] == ["colonizer"]:
            add("pending_colony_ship", ref, {"ship_id": ref, **current,
                "designation_menu": None}, f"ships/{ref}/fleet,colonization_data -> current owned fleet",
                ("set_pending_colony_designation",))

    module = ideology._module(index, owner)
    if module is not None:
        adopted = _id(module.one("adopted_ideology"))
        detected = set(_refs(module, "detected_ideologies"))
        active = ideology._active(index, module)
        table = ideology._ideologies(index)
        for ref, raw in sorted(table.items()):
            row = _parse(raw) if raw else None
            if row is None:
                continue
            custodian = _id(row.one("custodian")) == owner
            if ref not in detected | ({adopted} if adopted is not None else set()) and not custodian:
                continue
            name = _section(row, "name")
            add("ideology_action_state", ref, {"ideology_id": ref,
                "detected_by_actor": ref in detected, "adopted_by_actor": adopted == ref,
                "actor_is_custodian": custodian,
                "literal_name": text(_string(name.one("key"))) if name is not None and name.one("literal") == "yes" else None,
                "literal_name_recorded": name is not None and name.one("literal") == "yes",
                "queued_action_keys": ideology._queue(module, ref),
                "abandoning": any(flag["key"] == "abandoning_ideology" for flag in _flags(country))
                    if adopted == ref else None,
                "current_action_menu": None}, f"ideologies/ideologies/{ref}/name + " + path
                + "/modules/standard_ideology_module", tuple(ideology.MODELS))
            if adopted == ref:
                for pos, tenet in enumerate(active or ()):
                    # Type/tier already exist in the ordinary willpower summary.
                    add("active_tenet_slot", tenet["tenet_id"], {"ideology_id": ref,
                        "tenet_id": tenet["tenet_id"], "index": pos},
                        path + "/modules/standard_ideology_module/active_tenets -> tenets",
                        (ideology.REROLL,))
            if adopted == ref and custodian:
                for pos, group in enumerate(ideology._pending(row)):
                    add("pending_tenet_group", f"{ref}:{pos}", {"ideology_id": ref, "index": pos,
                        "definition_keys": group["keys"], "reroll_count_recorded": group["rerolls"],
                        "tier": None, "native_selectable_options": None,
                        "menu_status": "saved_pending_definition_keys; current_tier_and_native_menu_unknown"},
                        f"ideologies/ideologies/{ref}/pending_tenets[{pos}]",
                        (ideology.SELECT, ideology.REROLL))
    return records


def complete_governance(base, index, owner, *, game_date, snapshot_id, source="save"):
    """Compose into the same dataset; reject rebinding across actor/date/hash."""
    if (base.get("schema") != "ogas.governance_observations.v1"
            or base.get("country_id") != str(owner) or base.get("snapshot_id") != snapshot_id
            or base.get("game_date") != game_date):
        raise ValueError("governance_completion_outside_pinned_snapshot")
    country = _country(index, owner)
    for row in base["records"]:
        provenance = row.get("provenance", {})
        if (row.get("country_id") != str(owner)
                or provenance.get("country_id") != str(owner)
                or provenance.get("snapshot_id") != snapshot_id
                or provenance.get("game_date") != game_date):
            raise ValueError("governance_record_outside_pinned_snapshot")
    result = deepcopy(base)
    capital = _id(country.one("capital"))
    linked = local.colony(index, owner, capital) if capital is not None else None
    for row in result["records"]:
        if row["kind"] == "government":
            row["details"].update({"capital_colony_id": capital if linked else None,
                "capital_planet_id": linked["planet_id"] if linked else None,
                "government_date_recorded": text(_string(country.one("government_date"))),
                "capital_date_recorded": text(_string(country.one("capital_date")))})
            row["provenance"]["path"] = (row["provenance"].get("path", "")
                + f" + country/{owner}/capital,government_date,capital_date"
                + " + colony/carrier -> reciprocal planet.colony")
        elif row["kind"] == "agenda":
            row["details"].update({"normal_launch_ready": None, "early_launch_allowed": None,
                "launch_status_source": "current_finish_agenda_IsValid_not_recorded"})
    result["records"].extend(additional_records(index, owner, game_date=game_date, snapshot_id=snapshot_id, source=source))
    return result


def correct_pending_summary(summary, index, owner):
    """Remove a false legacy empty-menu claim; do not replace it with rule offers."""
    if not isinstance(summary, dict) or not isinstance(summary.get("willpower"), dict):
        return summary
    module = ideology._module(index, owner)
    ref = _id(module.one("adopted_ideology")) if module is not None else None
    raw = ideology._ideologies(index).get(ref)
    row = _parse(raw) if raw else None
    if row is None or _id(row.one("custodian")) != owner or not any(
            group["keys"] for group in ideology._pending(row)):
        return summary
    result = deepcopy(summary)
    result["willpower"]["selectable_tenets"] = None
    result["willpower"]["selectable_tenets_status"] = "saved_pending_keys_are_definitions; native_tier_menu_unknown"
    return result
