"""The pending department actions share the existing offer boundary and receipt tiers."""
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from iag.applications.native_discovery import _query
from iag.applications.native_tools import instance_query_name
from iag.harness.contracts import AgentRole
from iag.harness.native import NativeHarnessAdapter
from iag.harness.tools import LazyToolRegistry, ModelToolSession
from iag.platform.native_composition import DESKTOP_ROLES, desktop_bindings
from iag.rules.saved_department_actions import SavedDepartmentRules
from iag.stellaris.execution.action_registry import builtin_action_registry
from iag.stellaris.execution.capability_provider import PhaseTwoCapabilityProvider
from iag.stellaris.execution.department_actions import (
    DEPARTMENT_ACTIONS, WINDOWS_SHIP_ACTIONS, WINDOWS_UPGRADE_ACTIONS, department_parameters,
    windows_ship_bindings, windows_upgrade_bindings,
)
from iag.stellaris.execution.department_save_effects import department_transition
from iag.stellaris.execution.native_capabilities import generated_capability
from iag.stellaris.execution.native_play import NativePlayService
from iag.stellaris.execution.native_runtime import NativeProbeBinding, NativeRuntimeClient, NativeRuntimeError
from iag.stellaris.execution.tests.test_expanded_native_codec import catalog
from iag.stellaris.execution.tests.test_native_capabilities import context
from iag.stellaris.execution.save_reconciliation import EFFECT_READERS


from iag.stellaris.execution.leader_actions import LEADER_ACTIONS
from iag.stellaris.execution.expansion_contracts import EXPANSION_ACTIONS

TARGETS = {
    "auto_research": {"area": "physics", "enabled": True},
    "cancel_special_project": {"special_project_id": 2, "expected_project_key": "DPORTAL_PROJECT_SCIENCE"},
    "leave_archaeological_site": {"archaeological_site_id": 5},
    "configure_auto_buy": {"enabled": True},
    "configure_auto_culling": {"enabled": True, "ship_category_key": "space_amoeba"},
    "negotiate_subject_agreement": {"agreement_id": 0, "target_country_id": 8,
                                    "subject_diplomacy": "subject_can_do_diplomacy_but_not_vote"},
    "set_espionage_operation_auto_accept": {"spy_network_id": 266, "operation_id": 452984832, "enabled": False},
    "cancel_construction": {"queue_id": 30, "queue_item_id": 45},
    "reorder_construction": {"queue_id": 30, "queue_item_id": 45, "priority": "raise_once"},
    "toggle_building_enabled": {"colony_id": 10, "building_object_id": 31, "enabled": False},
    "demolish_district": {"colony_id": 10, "district_type": "district_city"},
    "downgrade_building": {"colony_id": 10, "building_object_id": 31},
    "dismantle_starbase": {"starbase_id": 0},
    "downgrade_starbase": {"starbase_id": 0},
    "dismantle_starbase_component": {"starbase_id": 0, "component_type": "module", "slot_index": 0},
    "freeze_galactic_proposal": {"resolution_id": 2},
    "end_senate_session": {"resolution_id": 2},
    "veto_galactic_proposal": {"resolution_id": 2},
    "borrow_galactic_diplomatic_weight": {"resolution_id": 14, "target_country_id": 8, "favors": 1},
    "propose_subject_agreement": {"operation": "demand_subjugation", "target_country_id": 8},
    "establish_spy_network": {"spy_network_id": 267, "leader_id": 419430402},
    "gather_spy_network_information": {"spy_network_id": 267, "operation_type_key": "operation_gather_information"},
    "cancel_spy_network_operation": {"spy_network_id": 266, "operation_id": 452984832},
    "declare_war": {"target_country_id": 8, "war_goal_type_key": "wg_humiliation"},
    "set_defender_war_goal": {"war_id": 7, "war_goal_type_key": "wg_humiliation"},
    "offer_status_quo_peace": {"war_id": 7, "target_country_id": 8},
    "offer_surrender": {"war_id": 7, "target_country_id": 8},
    "offer_force_demands": {"war_id": 7, "target_country_id": 8},
    "change_subject_relationship": {"operation": "release_subject", "target_country_id": 8, "agreement_id": 0},
    "add_system_claim": {"system_id": 4, "claim_count": 1},
    "remove_system_claim": {"system_id": 4, "claim_count": 1},
    "track_first_contact": {"first_contact_id": 3, "enabled": True},
    "pin_first_contact": {"first_contact_id": 3, "enabled": False},
    "track_event_chain": {"event_chain": "first_league_chain", "enabled": True},
    "pin_event_chain": {"event_chain": "first_league_chain", "enabled": False},
    "delete_ship_design": {"design_id": 100},
    "configure_auto_ship_design": {"enabled": True},
    "set_ship_design_upgrade_target": {"design_id": 101, "ship_ids": [11, 12]},
    "clear_blocker": {"colony_id": 0, "deposit_id": 0},
    "resettle_population": {"source_colony_id": 33, "pop_group_id": 184549382, "target_colony_id": 3221225472},
    "set_colony_designation": {"colony_id": 33, "designation": "col_generator"},
    "prioritize_job": {"colony_id": 33, "job_type": "technician"},
    "change_job_workforce_limit": {"colony_id": 33, "job_id": 42, "delta": -100},
    "change_job_automated_workforce_limit": {"colony_id": 33, "job_id": 42, "delta": 100},
    "recruit_army": {"source_colony_id": 33, "army_type": "assault_army", "species_id": 1, "quantity": 1},
    "cancel_army_recruitment": {"source_colony_id": 33, "item_id": 12, "army_type": "assault_army", "species_id": 1},
    "start_terraforming": {"planet_id": 3, "terraform_link_index": 7, "target_class": "pc_ocean"},
    "cancel_terraforming": {"planet_id": 3, "expected_target_class": "pc_ocean"},
    "build_district": {"colony_id": 3221225472, "district_type": "district_generator"},
    "build_zone": {"colony_id": 3221225472, "district_id": 229, "slot_index": 0, "zone_type": "zone_energy"},
    "set_starbase_module": {"starbase_id": 0, "component_id": "starbase_laser_battery", "slot_index": 2},
    "set_starbase_building": {"starbase_id": 0, "component_id": "hydroponics_bay", "slot_index": 1},
    "disable_edict": {"definition_key": "mining_subsidies"},
    "activate_ascension_perk": {"definition_key": "ap_technological_ascendancy"},
    "survey_system": {"fleet_id": 1, "system_id": 130},
    "build_mining_station": {"fleet_id": 16777402, "system_id": 130},
    "build_research_station": {"fleet_id": 660, "system_id": 217},
    "build_outpost": {"fleet_id": 2, "system_id": 335},
    **{action: {"leader_id": 327, **({"fleet_id": 1} if row.operation == "assign_ship" else
          {"planet_id": 3} if row.operation == "assign_planet" else
          {"council_position_id": 1} if row.operation == "assign_council" else {})}
       for action, row in LEADER_ACTIONS.items()},
    "select_event_option": {"open_event_id": 41, "option_index": 3},
    "propose_diplomatic_action": {"proposal": "research_agreement", "target_country_id": 8},
    "join_galactic_community": {},
    "leave_galactic_community": {},
    "change_federation_association": {"operation": "request_association", "target_country_id": 8, "federation_id": 0},
    "ask_to_leave_federation": {"target_country_id": 8, "operation": "ask_to_leave_federation"},
    "change_waystation_pact": {"target_country_id": 8, "operation": "form_waystation_pact"},
    "change_imperial_council": {"target_country_id": 8, "operation": "add_imperial_council_member"},
    "request_imperium_membership": {"target_country_id": 8, "operation": "ask_to_join_galactic_empire"},
    "reveal_presence": {"target_country_id": 8, "operation": "reveal_presence"},
    "change_pre_ftl_trade": {"target_country_id": 8, "operation": "pre_ftl_trade"},
    "change_pre_ftl_enlightenment": {"target_country_id": 8, "operation": "societal_enlightenment"},
    "change_ideological_rivalry": {"target_country_id": 8, "operation": "declare_ideological_rival"},
    "invite_adopt_ideology": {"target_country_id": 8, "operation": "invite_adopt_ideology"},
    "support_subject_independence": {"target_country_id": 8, "operation": "support_independence"},
    "change_secret_fealty": {"target_country_id": 8, "operation": "pledge_secret_fealty"},
    "change_subject_integration": {"target_country_id": 8, "operation": "integrate_subject"},
    "offer_trade_deal": {"target_country_id": 8, "resource": "minerals", "amount": 73, "years": 0},
    "cancel_trade_deal": {"target_country_id": 8, "deal_id": 0},
    "change_diplomatic_relationship": {"operation": "declare_rivalry", "target_country_id": 8},
    "end_diplomatic_agreement": {"agreement": "research_agreement", "target_country_id": 8},
    "assign_diplomatic_leader": {"duty": "improve_relations", "leader_id": 327, "destination_id": 8},
    "create_federation": {"recipient_country_id": 8, "federation_type": "default_federation"},
    "join_federation": {"recipient_country_id": 8, "federation_id": 4},
    "propose_galactic_resolution": {"definition": "resolution_test", "target": None},
    "invite_to_federation": {"recipient_country_id": 8, "federation_type": "default_federation"},
    "leave_federation": {"federation_id": 4},
    "kick_from_federation": {"federation_id": 4, "target_country_id": 8},
    "propose_federation_law": {"federation_id": 4, "law": "fleet_contribution_medium"},
    "enable_edict": {"definition_key": "mining_subsidies"},
    "set_empire_policy": {"policy_group_key": "diplomatic_stance", "policy_option_key": "diplo_stance_cooperative",
                          "policy_option_index": 1},
    "activate_tradition": {"definition_key": "tr_diplomacy_adopt"},
    "enact_planet_decision": {"colony_id": 536870912, "definition_key": "decision_planet_luxuries_boost"},
    "market_buy_resource": {"resource_key": "minerals", "lots": 1},
    "market_sell_resource": {"resource_key": "minerals", "lots": 1},
    "build_colony_ship": {"shipyard_starbase_id": 0, "design_id": 9, "species_id": 0, "queue": 3, "source_ship": 7},
    "colonize_with_existing_ship": {"colony_ship_fleet_id": 3, "target_planet_id": 2147483649},
    "upgrade_building": {"colony_id": 536870912, "zone_id": 229, "building_object_id": 0,
                         "target_building_id": "building_major_capital", "queue": 70},
    "build_ship": {"shipyard_starbase_id": 0, "design_id": 8, "quantity": 1, "queue": 3, "source_ship": 6},
    "upgrade_starbase": {"starbase_id": 0, "target_level": "starbase_level_starhold", "queue": 2},
    "upgrade_fleet": {"fleet_id": 3, "shipyard_starbase_id": 0},
    "repair_fleet": {"fleet_id": 3},
    "reinforce_selected_fleet": {"fleet_template_id": 0},
    "return_fleet_to_base": {"fleet_id": 1},
    "research_anomaly": {"fleet_id": 1, "planet_id": 3097},
    "excavate_archaeological_site": {"fleet_id": 1, "archaeological_site_id": 5},
    "start_special_project": {"special_project_id": 2},
    "assign_special_project": {"fleet_id": 2, "special_project_id": 12},
    "disband_fleet": {"fleet_id": 3},
    "merge_fleets": {"fleet_id": 3, "other_fleet_id": 4},
    "adopt_ideology": {"ideology_id": 0},
    "abandon_ideology": {"ideology_id": 0},
    "select_ideology_tenet": {"ideology_id": 0, "tenet_id": 3},
    "reroll_ideology_tenets": {"ideology_id": 0, "tier": 3},
    "build_galactic_hall": {"fleet_id": 3, "planet_id": 96, "structure_key": "galactic_halls_0_xenophile"},
    "build_galactic_hall_module": {"megastructure_id": 10, "module_key": "galactic_hall_module_integration"},
    "build_arkship_galactic_hall": {"starbase_id": 4, "slot_index": 0, "module_key": "arkship_galactic_hall"},
    "order_cultural_envoy_conversion": {"fleet_id": 1867, "ship_id": 3543, "planet_id": 3},
    "demolish_building": {"colony_id": 536870912, "building_object_id": 0},
}


# Five science fixtures adopted from product@f216bdd8; subsequent T-378 rows
# cover the explicit semantic contracts, without claiming Native eligibility.
TARGETS.update({'abort_dismantle_megastructure': {'megastructure_id': 7},
 'add_fleet_template_ship': {'count': 1, 'design_id': 36, 'growth_stage': 0, 'fleet_template_id': 0},
 'auto_research': {'area': 'physics', 'enabled': True},
 'build_megastructure': {'fleet_id': 2,
                         'planet_id': 159,
                         'structure_key': 'habitat_0',
                         'system_id': 217,
                         'x': 0,
                         'y': -250000},
 'build_megastructure_module': {'megastructure_id': 7,
                                'module_key': 'galactic_hall_module_integration',
                                'slot_index': 0},
 'cancel_army_recruitment': {'army_type': 'assault_army',
                             'item_id': 5,
                             'source_colony_id': 33,
                             'species_id': 0},
 'cancel_construction': {'queue_id': 3, 'queue_item_id': 5},
 'cancel_special_project': {'expected_project_key': 'DPORTAL_PROJECT_SCIENCE', 'special_project_id': 2},
 'cancel_terraforming': {'expected_target_class': 'pc_ocean', 'planet_id': 3},
 'change_job_automated_workforce_limit': {'colony_id': 33, 'delta': -199, 'job_id': 16778553},
 'change_job_workforce_limit': {'colony_id': 33, 'delta': -100, 'job_id': 16778553},
 'configure_auto_buy': {'enabled': True},
 'configure_auto_culling': {'enabled': True, 'ship_category_key': 'space_amoeba'},
 'configure_auto_ship_design': {'enabled': True},
 'create_fleet': {'ship_id': 3},
 'delete_ship_design': {'design_id': 8},
 'demolish_district': {'colony_id': 33, 'district_type': 'district_generator'},
 'dismantle_megastructure': {'megastructure_id': 7},
 'dismantle_megastructure_module': {'expected_module_key': 'galactic_hall_module_integration',
                                    'megastructure_id': 7,
                                    'slot_index': 0},
 'dismantle_starbase': {'starbase_id': 0},
 'dismantle_starbase_component': {'component_type': 'module', 'slot_index': 0, 'starbase_id': 0},
 'downgrade_building': {'building_object_id': 7, 'colony_id': 33},
 'downgrade_starbase': {'starbase_id': 0},
 'leave_archaeological_site': {'archaeological_site_id': 5},
 'overclock_megastructure': {'megastructure_id': 7, 'overclock_key': 'test_overclock'},
 'overwrite_fleet_template': {'template_id': 0},
 'prioritize_job': {'colony_id': 33, 'job_type': 'healthcare'},
 'recruit_army': {'army_type': 'assault_army', 'quantity': 1, 'source_colony_id': 33, 'species_id': 0},
 'remove_fleet_template_ship': {'count': 1, 'design_id': 36, 'growth_stage': 0, 'fleet_template_id': 0},
 'reorder_construction': {'priority': 'lower_once', 'queue_id': 3, 'queue_item_id': 5},
 'retrofit_template_design': {'from_design_id': 36,
                              'from_growth_stage': 0,
                              'template_id': 0,
                              'to_design_id': 37,
                              'to_growth_stage': 0},
 'set_home_base': {'starbase_id': 0, 'template_id': 0},
 'set_ship_design_upgrade_target': {'design_id': 36, 'ship_ids': [3]},
 'split_fleet_template': {'template_id': 0},
 'start_terraforming': {'planet_id': 3, 'target_class': 'pc_ocean', 'terraform_link_index': 0},
 'terraform_fleet': {'fleet_id': 2, 'planet_id': 159},
 'toggle_building_enabled': {'building_object_id': 7, 'colony_id': 33, 'enabled': False},
 'transfer_ships': {'fleet_id': 4, 'ship_ids': [3]},
 'upgrade_defense_platforms': {'starbase_id': 0},
 'upgrade_megastructure': {'megastructure_id': 7, 'structure_key': 'orbital_arc_furnace_2'}})


TARGETS.update({
    "select_council_agenda": {"agenda_key": "agenda_infinite_opportunities"},
    "launch_council_agenda": {"agenda_key": "agenda_give_and_take"},
    "launch_council_agenda_early": {"agenda_key": "agenda_give_and_take"},
    "ascend_colony": {"colony_id": 3221225472},
    "set_situation_approach": {"situation_id": 0, "approach_key": "approach_voidworm_plague_do_nothing"},
})

_T378_DESKTOP_ACTIONS = frozenset(('abort_dismantle_megastructure', 'add_fleet_template_ship', 'auto_research', 'build_megastructure', 'build_megastructure_module', 'cancel_army_recruitment', 'cancel_construction', 'cancel_special_project', 'cancel_terraforming', 'change_job_automated_workforce_limit', 'change_job_workforce_limit', 'configure_auto_buy', 'configure_auto_culling', 'configure_auto_ship_design', 'create_fleet', 'delete_ship_design', 'demolish_district', 'disband_fleet', 'dismantle_megastructure', 'dismantle_megastructure_module', 'dismantle_starbase', 'dismantle_starbase_component', 'downgrade_building', 'downgrade_starbase', 'leave_archaeological_site', 'overclock_megastructure', 'overwrite_fleet_template', 'prioritize_job', 'recruit_army', 'remove_fleet_template_ship', 'reorder_construction', 'retrofit_template_design', 'set_home_base', 'set_ship_design_upgrade_target', 'split_fleet_template', 'start_terraforming', 'terraform_fleet', 'toggle_building_enabled', 'transfer_ships', 'upgrade_defense_platforms', 'upgrade_megastructure'))


TARGETS.update({
    "activate_relic": {"relic_key": "r_owned"},
    "artifact_action": {"action_key": "artifact_work"},
    "activate_astral_action": {"action_key": "action_boost", "system_id": 7},
    "activate_accord": {"relation_id": 16, "patron_key": "our_patron", "accord_key": "ACCORD_WORK"},
    "unlock_exhibit": {"exhibit_id": 0, "expected_specimen_key": "adakkaria_propaganda_poster"},
    "toggle_exhibit": {"exhibit_id": 0, "expected_specimen_key": "adakkaria_propaganda_poster", "enabled": True},
    "sell_specimen": {"exhibit_id": 0, "expected_specimen_key": "adakkaria_propaganda_poster"},
    "store_specimen": {"exhibit_id": 0, "expected_specimen_key": "adakkaria_propaganda_poster"},
    "display_specimen": {"exhibit_id": 0, "expected_specimen_key": "adakkaria_propaganda_poster"},
})
_T378_DESKTOP_ACTIONS |= frozenset({
    "activate_relic", "artifact_action", "activate_astral_action", "activate_accord",
    "unlock_exhibit", "toggle_exhibit", "sell_specimen", "store_specimen", "display_specimen",
})


_T378_DESKTOP_ACTIONS |= frozenset(("select_council_agenda", "launch_council_agenda", "launch_council_agenda_early", "ascend_colony", "set_situation_approach"))


TARGETS.update({
    "set_species_rights": {"species_id": 1996488705, "template_species_id": 51},
    "set_default_species_rights": {"template_species_id": 51},
    "reset_species_rights": {"species_id": 51},
    "set_default_species": {"species_id": 51},
    "set_ai_robot_settings": {"can_build_robots": True, "robot_colonies": "0",
                              "robot_colonies_with_free_buildings": "0"},
})
_T378_DESKTOP_ACTIONS |= frozenset({
    "set_species_rights", "set_default_species_rights", "reset_species_rights",
    "set_default_species", "set_ai_robot_settings",
})

TARGETS.update({
    "unlock_council_position": {"council_position_type": "councilor_beacon_of_liberty"},
    "add_council_position": {"council_position_id": 22, "leader_id": 124},
    "select_leader_trait": {"leader_id": 124, "trait_key": "leader_trait_adaptable"},
})
_T378_DESKTOP_ACTIONS |= frozenset(("unlock_council_position", "add_council_position", "select_leader_trait"))


TARGETS.update({
    "delete_species_template": {
        "species_id": 16777281
    },
    "create_species_template": {
        "source_species_id": 1996488705
    },
    "update_species_template": {
        "source_species_id": 1996488705,
        "species_id": 16777281
    },
    "apply_species_template": {
        "source_colony_id": 3221225472,
        "species_id": 1996488705,
        "template_species_id": 16777281
    },
    "create_and_apply_species_template": {
        "source_colony_id": 3221225472,
        "species_id": 1996488705,
        "source_species_id": 1996488705
    },
    "uplift_species": {
        "source_colony_id": 3221225472,
        "species_id": 1996488705
    }
})
_T378_DESKTOP_ACTIONS |= frozenset(('delete_species_template', 'create_species_template', 'update_species_template', 'apply_species_template', 'create_and_apply_species_template', 'uplift_species'))


TARGETS.update({'set_colony_automation': {'colony_id': 3221225472, 'enabled': True}, 'set_pending_colony_designation': {'ship_id': 2032, 'designation': 'col_arkship_fortress_knights', 'automation': True}, 'create_sector': {'colony_id': 33}, 'add_planet_to_sector': {'colony_id': 3221225472, 'sector_id': 0}, 'remove_planet_from_sector': {'colony_id': 3221225472, 'sector_id': 0}, 'set_sector_auto_expand': {'sector_id': 0, 'enabled': False}, 'move_sector_capital': {'colony_id': 33, 'sector_id': 0}, 'delete_sector': {'sector_id': 0}, 'move_capital': {'colony_id': 33}})
_T378_DESKTOP_ACTIONS |= frozenset(('set_colony_automation', 'set_pending_colony_designation', 'create_sector', 'add_planet_to_sector', 'remove_planet_from_sector', 'set_sector_auto_expand', 'move_sector_capital', 'delete_sector', 'move_capital'))

_COMPLETE_DESIGN = {
    "name": "Contract design", "entity": "", "graphical_culture": "mammalian_01",
    "role": "", "fleet_specialization_tag": "", "upgrade_components_automatically": False,
    "growth_stages": [{
        "ship_size": "corvette", "parent": 0xFFFFFFFF,
        "sections": [{"slot": "mid", "template": "CORVETTE_MID_M1S1", "components": []}],
        "required_components": [],
    }],
}
TARGETS.update({
    "create_ship_design_value": {"blueprint": _COMPLETE_DESIGN},
    "update_ship_design_value": {"design_id": 36, "blueprint": _COMPLETE_DESIGN},
})
_T378_DESKTOP_ACTIONS |= frozenset(("create_ship_design_value", "update_ship_design_value"))


TARGETS.update({'embark_armies': {'army_ids': [20], 'retreat': False}, 'disband_army': {'army_ids': [228]}, 'toggle_planet_army_deploy_in_orbit': {'planet_id': 3, 'colony_id': 3221225472}, 'toggle_colony_include_in_army_builder': {'planet_id': 3, 'colony_id': 3221225472}, 'toggle_fleet_rally_troops': {'fleet_id': 668}})
_T378_DESKTOP_ACTIONS |= frozenset(('embark_armies', 'disband_army', 'toggle_planet_army_deploy_in_orbit', 'toggle_colony_include_in_army_builder', 'toggle_fleet_rally_troops'))

# T378.32: ready targets from recorded actual save; pending rows are contract-only.
TARGETS.update({'rename_fleet': {'fleet_id': 0, 'new_name': 'OGAS T378 Identity rename_fleet'}, 'rename_ship': {'ship_id': 0, 'new_name': 'OGAS T378 Identity rename_ship'}, 'rename_planet': {'planet_id': 3, 'new_name': 'OGAS T378 Identity rename_planet'}, 'rename_system': {'system_id': 0, 'new_name': 'OGAS T378 Identity rename_system'}, 'rename_leader': {'leader_id': 1761607680, 'new_name': 'OGAS T378 Identity rename_leader'}, 'rename_country': {'new_name': 'OGAS T378 Identity rename_country'}, 'rename_species': {'species_id': 1, 'new_name': 'N', 'new_plural': 'Ns', 'new_adjective': 'N'}, 'rename_army': {'army_id': 20, 'new_name': 'OGAS T378 Identity rename_army'}, 'rename_sector': {'sector_id': 0, 'new_name': 'OGAS T378 Identity rename_sector'}, 'rename_faction': {'faction_id': 1, 'new_name': 'N'}, 'rename_ruler_titles': {'male_title': 'M', 'female_title': 'F', 'heir': False}, 'rename_council_titles': {'council_position_id': 1, 'male_title': 'M', 'female_title': 'F'}, 'rename_waystation_network': {'waystation_network_id': 0, 'new_name': 'OGAS T378 Identity rename_waystation_network'}})
_T378_DESKTOP_ACTIONS |= frozenset(('rename_fleet', 'rename_ship', 'rename_planet', 'rename_system', 'rename_leader', 'rename_country', 'rename_army', 'rename_sector', 'rename_waystation_network'))

TARGETS.update({'adopt_ideology': {'ideology_id': 0}, 'abandon_ideology': {'ideology_id': 0}, 'select_ideology_tenet': {'ideology_id': 0, 'tenet_key': 'tenet_unity', 'tier': 1, 'index': 0}, 'reroll_ideology_tenets': {'ideology_id': 0, 'tier': 1, 'index': 0, 'amendment': False}, 'cancel_ideology_action': {'ideology_id': 0, 'action_key': 'unit_test_lasting_action'}, 'rename_ideology': {'ideology_id': 0, 'new_name': 'Contract ideology'}})
_T378_DESKTOP_ACTIONS |= frozenset(('adopt_ideology', 'abandon_ideology', 'select_ideology_tenet', 'reroll_ideology_tenets', 'cancel_ideology_action', 'rename_ideology'))

TARGETS.update({'rename_fleet': {'fleet_id': 0, 'new_name': 'OGAS T378 Identity rename_fleet'}, 'rename_ship': {'ship_id': 0, 'new_name': 'OGAS T378 Identity rename_ship'}, 'rename_planet': {'planet_id': 3, 'new_name': 'OGAS T378 Identity rename_planet'}, 'rename_system': {'system_id': 0, 'new_name': 'OGAS T378 Identity rename_system'}, 'rename_leader': {'leader_id': 1761607680, 'new_name': 'OGAS T378 Identity rename_leader'}, 'rename_country': {'new_name': 'OGAS T378 Identity rename_country'}, 'rename_species': {'species_id': 1996488705, 'new_name': 'OGAS Literal Species', 'new_plural': 'OGAS Literal Plural', 'new_adjective': 'OGAS Literal Adjective'}, 'rename_army': {'army_id': 20, 'new_name': 'OGAS T378 Identity rename_army'}, 'rename_sector': {'sector_id': 0, 'new_name': 'OGAS T378 Identity rename_sector'}, 'rename_faction': {'faction_id': 8, 'new_name': 'OGAS Literal Faction'}, 'rename_ruler_titles': {'male_title': 'OGAS Ruler Male', 'female_title': 'OGAS Ruler Female', 'heir': False}, 'rename_council_titles': {'male_title': 'OGAS Council Male', 'female_title': 'OGAS Council Female', 'council_position_id': 21}, 'rename_waystation_network': {'waystation_network_id': 0, 'new_name': 'OGAS T378 Identity rename_waystation_network'}})
_T378_DESKTOP_ACTIONS |= frozenset(('rename_fleet', 'rename_ship', 'rename_planet', 'rename_system', 'rename_leader', 'rename_country', 'rename_species', 'rename_army', 'rename_sector', 'rename_faction', 'rename_ruler_titles', 'rename_council_titles', 'rename_waystation_network'))

TARGETS.update({'set_autopick_leader_traits': {'country_id': 0}, 'emergency_election': {'country_id': 0}, 'elect_ruler': {'leader_id': 9}, 'support_election_candidate': {'leader_id': 9}, 'faction_action': {'faction_id': 8, 'action_key': 'promote_faction'}, 'change_civics': {'authority_key': 'auth_democratic', 'civic_keys': ['civic_beacon_of_liberty']}, 'hire_and_assign_leader': {'leader_id': 520093709, 'destination_type': 'colony', 'destination_id': 3221225472, 'reset_cooldown': True}})
_T378_DESKTOP_ACTIONS |= frozenset(('set_autopick_leader_traits', 'emergency_election', 'elect_ruler', 'support_election_candidate', 'faction_action', 'change_civics', 'hire_and_assign_leader'))

def _parameters(action):
    from iag.stellaris.execution.product_actions import PRODUCT_ACTIONS, hook

    entry = PRODUCT_ACTIONS.get(action)
    return hook(entry.parameters)(action) if entry else department_parameters(action)


# Synthetic configuration targets only; runtime groups use current saved refs.
TARGETS.update({
    "move_fleet_to_coordinate": {"fleet_id": 1, "queue": "replace", "system_id": 110, "x": 5.0, "y": 5.0},
    "orbit_planet": {"fleet_id": 2, "queue": "replace", "planet_id": 2395},
    "cancel_fleet_orders": {"fleet_id": 384, "order_id": 67},
    "fleet_mia": {"fleet_id": 3, "mode": "ordinary"},
    "set_fleet_stance": {"fleet_id": 417, "stance": "evasive"},
    "set_space_fauna_growth_stance": {"fleet_id": 644, "stance": "controlled"},
    "assist_detection": {"fleet_id": 660, "queue": "replace", "target_fleet_id": 0},
    "follow_fleet": {"fleet_id": 668, "queue": "replace", "target_fleet_id": 0, "attack": False},
    "explore_bypass": {"fleet_id": 675, "queue": "replace", "bypass_id": 7},
    "use_bypass": {"fleet_id": 698, "queue": "replace", "bypass_id": 7, "destination_bypass_id": 8},
    "lock_bypass": {"fleet_id": 16777402, "queue": "replace", "bypass_id": 7},
    "active_reconnaissance": {"fleet_id": 16777742, "queue": "replace", "planet_id": 1},
    "activate_cloaking": {"fleet_id": 1},
    "deactivate_cloaking": {"fleet_id": 1},
    "set_force_evasive_pathfinding": {"fleet_id": 1, "enabled": True},
    "land_armies": {"fleet_id": 668, "queue": "replace", "colony_id": 7},
    "switch_fleet_mission": {"fleet_id": 1, "mission": "synthetic_mission"},
    "set_fleet_automation": {"automation_group": 0, "keys": []},
})
_T378_DESKTOP_ACTIONS |= frozenset((
    "move_fleet_to_coordinate", "orbit_planet", "cancel_fleet_orders", "fleet_mia",
    "set_fleet_stance", "set_space_fauna_growth_stance", "switch_fleet_mission",
    "assist_detection", "follow_fleet", "explore_bypass", "use_bypass", "lock_bypass",
    "active_reconnaissance", "set_fleet_automation", "activate_cloaking",
    "deactivate_cloaking", "set_force_evasive_pathfinding", "land_armies"))

TARGETS["set_monthly_trade"] = {
    "resource_key": "minerals", "direction": "buy", "amount": 37, "price_limit": -1, "trade_id": 19,
}
TARGETS["build_observation_station"] = {
    "fleet_id": 2, "system_id": 0, "planet_id": 3, "queue": "last",
}
_T378_DESKTOP_ACTIONS |= frozenset(("set_monthly_trade", "build_observation_station"))

@pytest.mark.parametrize(("action", "target"), TARGETS.items())
def test_department_native_target_and_risk_contract(action, target):
    row = DEPARTMENT_ACTIONS[action]
    spec = builtin_action_registry().get(action)
    assert set(TARGETS) == set(DEPARTMENT_ACTIONS)
    assert spec.validate_target(target).model_dump(mode="json") == target
    with pytest.raises(ValidationError):
        spec.validate_target({**target, "unexpected_scope": 0})
    params = {p.name: p for p in _parameters(action)}
    # The resolution family exposes its untargeted department route separately;
    # structured targets remain in its exact semantic/native binding contract.
    expected = target if action != "propose_galactic_resolution" else {"definition": target["definition"]}
    assert set(expected) <= params.keys()
    assert {name for name, parameter in params.items() if parameter.required} <= expected.keys()
    _query(params, expected, {}, [], 1, {})
    for name, value in expected.items():
        encoded = params[name].encode(value)
        expected_encoded = (
            ("1" if value else "0") if type(value) is bool
            else ",".join(map(str, value)) if isinstance(value, (tuple, list))
            else str(value)
        )
        if params[name].parameter_type == "object":
            from iag.stellaris.execution.ship_design_integration_t378_targets import decode_value
            assert decode_value(encoded).model_dump(mode="json") == value
        elif params[name].parameter_type == "string_array":
            from iag.stellaris.execution.empire_remainder_t378_targets import civic_wire
            assert encoded == civic_wire(value)
        elif params[name].parameter_type == "native_text":
            assert encoded == "hex:" + value.encode("utf-8").hex()
        else:
            assert encoded == expected_encoded
        if type(value) is int:
            with pytest.raises(NativeRuntimeError):
                params[name].encode(True)
    if action.startswith("market_"):
        assert instance_query_name(action) == "inspect_market_trade"
    else:
        assert instance_query_name(action) == "inspect_native_instances"
    assert row.application == {"economy": "economy_governance", "military": "fleet_operations", "diplomacy": "etc"}[row.role]
    assert action in EFFECT_READERS
    assert (action in DESKTOP_ROLES) == (action in {*LEADER_ACTIONS, *EXPANSION_ACTIONS, *_T378_DESKTOP_ACTIONS,
        "cancel_construction", "reorder_construction", "toggle_building_enabled", "demolish_district",
        "downgrade_building", "dismantle_starbase", "downgrade_starbase", "dismantle_starbase_component",
        "activate_tradition", "market_buy_resource", "market_sell_resource", "enact_planet_decision",
        "upgrade_building", "upgrade_starbase", "build_ship", "build_colony_ship",
        "colonize_with_existing_ship", "merge_fleets", "build_district", "build_zone",
        "set_starbase_module", "set_starbase_building", "enable_edict", "disable_edict",
        "demolish_building", "set_empire_policy", "activate_ascension_perk", "upgrade_fleet", "repair_fleet",
        "reinforce_selected_fleet", "return_fleet_to_base", "research_anomaly",
        "excavate_archaeological_site", "start_special_project", "assign_special_project",
        "clear_blocker", "set_colony_designation", "resettle_population", "propose_diplomatic_action", "assign_diplomatic_leader",
        "create_federation", "join_federation", "propose_galactic_resolution", "invite_to_federation",
        "kick_from_federation", "propose_federation_law", "leave_federation", "end_diplomatic_agreement",
        "prioritize_job", "change_job_workforce_limit", "change_job_automated_workforce_limit",
        "recruit_army", "cancel_army_recruitment", "start_terraforming", "cancel_terraforming",
        "change_diplomatic_relationship", "offer_trade_deal", "cancel_trade_deal",
        "ask_to_leave_federation", "change_waystation_pact", "change_imperial_council", "request_imperium_membership",
        "reveal_presence", "change_pre_ftl_trade", "change_pre_ftl_enlightenment",
        "change_ideological_rivalry", "invite_adopt_ideology",
        "support_subject_independence", "change_secret_fealty", "change_subject_integration",
        "delete_ship_design", "configure_auto_ship_design", "set_ship_design_upgrade_target",
        "track_first_contact", "track_event_chain", "pin_first_contact", "pin_event_chain",
        "declare_war", "set_defender_war_goal", "offer_status_quo_peace", "offer_surrender", "offer_force_demands",
        "establish_spy_network", "gather_spy_network_information", "cancel_spy_network_operation",
        "negotiate_subject_agreement", "set_espionage_operation_auto_accept",
        "end_senate_session", "freeze_galactic_proposal", "veto_galactic_proposal", "borrow_galactic_diplomatic_weight",
        "add_system_claim", "remove_system_claim", "change_subject_relationship", "propose_subject_agreement",
        "join_galactic_community", "leave_galactic_community", "change_federation_association"})


def test_only_table_registered_tranche_has_desktop_bindings(tmp_path):
    bindings = desktop_bindings(tmp_path, "session", 0, "unused", set(TARGETS))["bindings"]
    assert len(bindings) == 4
    event, = [b for b in bindings if b["application_id"] == "event_choices"]
    assert event["domain"] == "general" and event["action_types"] == ["select_event_option"]
    assert {a for b in bindings for a in b["action_types"]} == {*LEADER_ACTIONS, *EXPANSION_ACTIONS, *_T378_DESKTOP_ACTIONS,
        "cancel_construction", "reorder_construction", "toggle_building_enabled", "demolish_district",
        "downgrade_building", "dismantle_starbase", "downgrade_starbase", "dismantle_starbase_component",
        "activate_tradition", "market_buy_resource", "market_sell_resource", "enact_planet_decision",
        "upgrade_building", "upgrade_starbase", "build_ship", "build_colony_ship",
        "colonize_with_existing_ship", "merge_fleets", "select_event_option", "build_district", "build_zone",
        "set_starbase_module", "set_starbase_building", "enable_edict", "disable_edict",
        "demolish_building", "set_empire_policy", "activate_ascension_perk", "upgrade_fleet", "repair_fleet",
        "reinforce_selected_fleet", "return_fleet_to_base", "research_anomaly",
        "excavate_archaeological_site", "start_special_project", "assign_special_project",
        "clear_blocker", "set_colony_designation", "resettle_population", "propose_diplomatic_action", "assign_diplomatic_leader",
        "create_federation", "join_federation", "propose_galactic_resolution", "invite_to_federation",
        "kick_from_federation", "propose_federation_law", "leave_federation", "end_diplomatic_agreement",
        "prioritize_job", "change_job_workforce_limit", "change_job_automated_workforce_limit",
        "recruit_army", "cancel_army_recruitment", "start_terraforming", "cancel_terraforming",
        "change_diplomatic_relationship", "offer_trade_deal", "cancel_trade_deal",
        "ask_to_leave_federation", "change_waystation_pact", "change_imperial_council", "request_imperium_membership",
        "reveal_presence", "change_pre_ftl_trade", "change_pre_ftl_enlightenment",
        "change_ideological_rivalry", "invite_adopt_ideology",
        "support_subject_independence", "change_secret_fealty", "change_subject_integration",
        "delete_ship_design", "configure_auto_ship_design", "set_ship_design_upgrade_target",
        "track_first_contact", "track_event_chain", "pin_first_contact", "pin_event_chain",
        "declare_war", "set_defender_war_goal", "offer_status_quo_peace", "offer_surrender", "offer_force_demands",
        "establish_spy_network", "gather_spy_network_information", "cancel_spy_network_operation",
        "negotiate_subject_agreement", "set_espionage_operation_auto_accept",
        "end_senate_session", "freeze_galactic_proposal", "veto_galactic_proposal", "borrow_galactic_diplomatic_weight",
        "add_system_claim", "remove_system_claim", "change_subject_relationship", "propose_subject_agreement",
        "join_galactic_community", "leave_galactic_community", "change_federation_association"}
    assert desktop_bindings(tmp_path, "session", 0, "unused", set())["bindings"] == []


def test_windows_ship_producer_and_legacy_target():
    assert windows_ship_bindings("build_ship", TARGETS["build_ship"]) == {"queue": 3, "buildable": "ship.0.3.8.6.shipyard"}
    assert windows_ship_bindings("build_colony_ship", TARGETS["build_colony_ship"]) == {
        "queue": 3, "buildable": "colony_ship.3.9.0.7.none",
    }
    assert {state.value for state in WINDOWS_SHIP_ACTIONS.values()} == {"build_validation_pending"}
    ship = TARGETS["build_ship"]
    spec = builtin_action_registry().get("build_ship")
    legacy = {"shipyard_starbase_id": 0, "design_id": 8, "quantity": 2}
    assert spec.validate_target(legacy).model_dump() == legacy
    with pytest.raises(ValueError, match="require a queue"):
        windows_ship_bindings("build_ship", legacy)
    with pytest.raises(ValidationError, match="exactly one"):
        windows_ship_bindings("build_ship", {**ship, "quantity": 2})
    assert windows_ship_bindings("build_ship", {**ship, "source_ship": None}) == {
        "queue": 3, "buildable": "ship.0.3.8.shipyard"}
    assert windows_ship_bindings("build_colony_ship", {**TARGETS["build_colony_ship"], "source_ship": None}) == {
        "queue": 3, "buildable": "colony_ship.3.9.0.none"}
    with pytest.raises(ValidationError, match="fallback requires an expected queue"):
        windows_ship_bindings("build_ship", {**ship, "queue": None})


def test_windows_upgrade_producer_bindings_and_legacy_semantic_targets():
    building, starbase = TARGETS["upgrade_building"], TARGETS["upgrade_starbase"]
    assert windows_upgrade_bindings("upgrade_building", building) == {
        "buildable": "building_upgrade.536870912.229.0.building_major_capital", "queue": 70,
    }
    assert windows_upgrade_bindings("upgrade_starbase", starbase) == {
        "buildable": "starbase_upgrade.0.starbase_level_starhold", "queue": 2,
    }
    assert set(WINDOWS_UPGRADE_ACTIONS) == {"upgrade_building", "upgrade_starbase"}
    assert {state.value for state in WINDOWS_UPGRADE_ACTIONS.values()} == {"build_validation_pending"}
    for action in WINDOWS_UPGRADE_ACTIONS:
        target = TARGETS[action]
        spec = builtin_action_registry().get(action)
        legacy = {name: value for name, value in target.items() if name not in {"queue", "zone_id"}}
        assert spec.validate_target(legacy).model_dump() == legacy
        with pytest.raises(ValueError, match="expected construction queue"):
            windows_upgrade_bindings(action, legacy)
        with pytest.raises(ValidationError):
            spec.validate_target({**target, "queue": 0xFFFFFFFF})
    with pytest.raises(ValidationError, match="both zone_id and queue"):
        windows_upgrade_bindings("upgrade_building", {**building, "zone_id": None})


@pytest.mark.parametrize(("action", "target"), TARGETS.items())
def test_saved_candidate_tool_is_not_a_quote(action, target, monkeypatch):
    # This boundary test injects saved candidates; domain readers have their own
    # snapshot/rules tests and must not be called with the query-only stub below.
    from dataclasses import replace
    from iag.stellaris.execution.product_actions import PRODUCT_ACTIONS
    if action in PRODUCT_ACTIONS:
        monkeypatch.setitem(PRODUCT_ACTIONS, action, replace(PRODUCT_ACTIONS[action],
            candidate_source="iag.stellaris.execution.product_hooks:saved_candidates"))
    item = DEPARTMENT_ACTIONS[action]
    handle = "b" * 32
    captured = {"schema": "saved_department_candidates.v1", "candidates": [{"parameters": target}]}
    provider = SimpleNamespace(campaign_id="s", authority=SimpleNamespace(actor_country_id=0, application_id=item.application),
        capabilities=lambda: [{"action_type": action, "description": action,
                                   "parameters": [p.model_dump(by_alias=True) for p in _parameters(action)]}],
        department_snapshot_source=lambda country: SimpleNamespace(query=lambda name, **_: captured))
    adapter = NativeHarnessAdapter({("s", "0", item.application): provider}, application_id=item.application, domain=item.role)

    class Registry:
        def catalog(self, *, session_id, country_id):
            return [definition.model_copy(update={"name": f"{item.application}__{definition.name}"}) if definition.read_only else definition
                    for definition in adapter.catalog(session_id=session_id, country_id=country_id)]

        def invoke(self, *, session_id, country_id, name, arguments, **_):
            return adapter.invoke(session_id=session_id, country_id=country_id,
                                  name=name.removeprefix(item.application + "__"), arguments=arguments)

    session = ModelToolSession(LazyToolRegistry(Registry()), session_id="s", country_id="0", role=AgentRole(item.role))
    preparation = session.handle(item.application + "__inspect_saved_action_candidates", {"action_type": action, "limit": 1})
    assert preparation["result"] == captured
    draft = {"tasks": [{"action": {"action_type": action, "arguments": {"instance_id": handle}}}]}
    assert 0 in session.current_offer_errors(draft)
    for args in ({"action_type": "different_department_action"}, {"action_type": action, "offset": 1}):
        with pytest.raises(ValueError):
            adapter.invoke(session_id="s", country_id="0", name="inspect_saved_action_candidates", arguments=args)


def test_settlement_requires_activity_specific_delta():
    date = (2200, 1, 1)
    assert department_transition("enable_edict", TARGETS["enable_edict"], 0,
        {"active": True, "started": "2200.01.01"}, {"active": True, "started": "2200.01.01"}, {}, date) is None
    assert department_transition("build_ship", {**TARGETS["build_ship"], "quantity": 2}, 0,
        {"queue_id": 7, "items": [10]}, {"queue_id": 7, "items": [10, 11]}, {}, date) is None
    assert department_transition("build_ship", TARGETS["build_ship"], 0,
        {"queue_id": 7, "items": [10]}, {"queue_id": 8, "items": [11]}, {}, date) is None
    assert department_transition("market_buy_resource", TARGETS["market_buy_resource"], 0,
        {"amount": 100}, {"amount": 200}, {}, date) is None
    assert department_transition("market_buy_resource", TARGETS["market_buy_resource"], 0,
        {"amount": 100}, {"amount": 300}, {"units_per_lot": 100}, date) is None
    assert department_transition("disband_fleet", TARGETS["disband_fleet"], 0,
        {"source": [10]}, {"source": [], "survivors": [10]}, {}, date) is None
    assert department_transition("merge_fleets", {"fleet_id": 3, "target_fleet_id": 4}, 0,
        {"source": [10], "destination": [12]}, {"source": [], "destination": [10]}, {}, date) is None


@pytest.mark.parametrize(("source", "destination", "decision"), [
    ([10, 12], [], False), ([], [12, 10], True), ([10], [12], None),
    ([10], [], None), ([10, 12], None, None), ([10], [12, 13], None),
])
def test_merge_receipt_distinguishes_opposite_effect_from_waiting(monkeypatch, source, destination, decision):
    from iag.stellaris.execution import department_save_effects as effects

    after = {"source": source, "destination": destination, "destination_linked_ships": destination}
    monkeypatch.setattr(effects, "measure_department_effect", lambda *args: after)
    before = {"source": [10], "destination": [12], "destination_linked_ships": [12]}
    posted = {"game_date": "2260.12.01", "department_effect_basis": {"before": before}}
    save = {"gamestate": "", "date": "2260.12.01", "name": "after.sav", "sha256": "a" * 64}
    target = {"fleet_id": 668, "target_fleet_id": 1362}
    evidence = effects.read_department_effect("merge_fleets", target, 0, save, posted)
    assert evidence["verified"] is decision
    assert evidence["expected"] == target
    assert evidence["observed"]["after"] == after
    if decision is False:
        assert evidence["reason"] == "fleet_merge_reversed"


def test_saved_colonization_and_merge_require_matching_targets(monkeypatch):
    monkeypatch.setattr("iag.rules.saved_department_actions.species_habitability_rule",
                        lambda *_: {"habitability": 0.8})

    def fleet(fleet_id, ship_class, system_id, sizes=("corvette",), complete=True):
        return {"fleet_id": fleet_id, "ship_class": ship_class, "player_controllable": True,
                "stationary_installation": False, "ship_ids": [fleet_id],
                "ship_size_evidence": {"complete": complete, "sizes": list(sizes)},
                "movement": {"state": "move_idle", "current_system_id": system_id}}

    fleets = [fleet(3, "shipclass_colonizer", 0), fleet(4, "shipclass_military", 0),
              fleet(5, "shipclass_military", 1), fleet(6, "shipclass_military", 0),
              fleet(7, "shipclass_military", 0, ("destroyer",)),
              fleet(8, "shipclass_military", 0, ("corvette", "destroyer")),
              fleet(9, "shipclass_military", 0, complete=False)]
    raw = {"country": {0: "fleets_manager={\n owned_fleets={ "
                          + " ".join(f"{{ fleet={row['fleet_id']} }}" for row in fleets)
                          + " }\n }"},
           "species_db": {7: 'traits={ trait="test" }'},
           "fleet": {row["fleet_id"]: "ship_class=" + row["ship_class"] for row in fleets},
           "ships": {row["fleet_id"]: f'fleet={row["fleet_id"]}\n colonization_data={{ species=7 }}' for row in fleets}}
    index = SimpleNamespace(numeric_map=raw.__getitem__, optional_numeric_map=raw.__getitem__)
    candidates = SavedDepartmentRules(None).bind(SimpleNamespace(index=index), {
        "country_id": 0, "snapshot_id": "fixture", "game_date": "2200.02.01", "game_version": "4.6.0",
        "domains": {"military": {"fleets": fleets}},
    }, None, "4.6.0")
    candidates.expansion = {"founder_species": {"species_id": 7}, "active_colonization_target_planet_ids": [13],
        "colonizable_planets": [{"planet_id": planet_id, "system_id": 0, "planet_class": "planet_type",
                                "minimum_habitability": 0.9 if planet_id == 12 else 0.7} for planet_id in (11, 12, 13)]}
    claims = candidates.query("colonize_with_existing_ship")["candidates"]
    assert [c["parameters"] for c in claims] == [{"colony_ship_fleet_id": 3, "target_planet_id": 11}]
    merges = candidates.query("merge_fleets", limit=1)
    assert not merges["truncated"]
    assert [c["parameters"] for c in merges["candidates"]] == [{"fleet_id": 4, "other_fleet_id": 6}]
    assert [c["parameters"] for c in candidates.query("merge_fleets")["candidates"]] == [
        {"fleet_id": 4, "other_fleet_id": 6}]
    evidence = merges["candidates"][0]["evidence"]
    assert evidence["same_ship_size"] == "corvette"
    assert evidence["fleet_ids_in_native_order"] == [4, 6]
    assert evidence["survivor_selection"] == "engine"
    assert "effective_command_limit" in evidence["runtime_checks"]


def test_policy_quote_uses_current_save_rules_and_preserves_legacy_target():
    target = TARGETS["set_empire_policy"]
    legacy = {k: v for k, v in target.items() if k != "policy_option_index"}
    spec = builtin_action_registry().get("set_empire_policy")
    assert spec.validate_target(legacy).model_dump(mode="json") == legacy
    save_date = "2260.01.01"
    saved = SimpleNamespace(visible={"game_date": save_date}, policy_target=lambda *_: target)
    service = SimpleNamespace(authority=SimpleNamespace(actor_country_id=0),
        client=SimpleNamespace(inspect_campaign_identity=lambda: {"date": save_date}),
        department_snapshot_source=lambda country: saved if country == 0 else None)

    assert NativePlayService.current_policy_target(service, legacy) == target
    assert NativePlayService.current_policy_target(service, target) == target
    with pytest.raises(ValueError, match="index differs"):
        NativePlayService.current_policy_target(service, {**target, "policy_option_index": 2})
    # The live clock can advance between sampling the actor and resolving its current rules.
    service.client.inspect_campaign_identity = lambda: {"date": "2260.01.02"}
    assert NativePlayService.current_policy_target(service, legacy) == target
    saved.policy_target = lambda *_: {**target, "policy_option_index": 2}
    with pytest.raises(ValueError, match="index differs"):
        NativePlayService.current_policy_target(service, target)
    service.authority.actor_country_id = 1
    with pytest.raises(ValueError, match="current scoped save"):
        NativePlayService.current_policy_target(service, legacy)
    service.authority.actor_country_id = 0
    service.client.inspect_campaign_identity = lambda: {}
    with pytest.raises(ValueError, match="current scoped save"):
        NativePlayService.current_policy_target(service, legacy)


def test_policy_member_transport_requires_advertising_runtime():
    directory = catalog().model_copy(update={"commands": ("add_policy_command",)})
    binding = NativeProbeBinding
    rows = (
        binding(field="country", storage_kind="ref", reference_type="CCountry", value=0),
        binding(field="policy", storage_kind="definition_pointer", reference_type="",
                value=0, text_value="economic_policy"),
        binding(field="option", storage_kind="definition_member", reference_type="policy", value=0),
    )
    kwargs = dict(command_name="add_policy_command", expected_world=20, expected_date=42,
                  candidate_identity="b" * 64, bindings=rows, country_id=0)
    with pytest.raises(NativeRuntimeError, match="Definition member"):
        NativeRuntimeClient._constraint_target_fields(catalog=directory, **kwargs)
    directory = directory.model_copy(update={"constraint_storage_kinds": ("ref", "definition_pointer", "definition_member")})
    assert NativeRuntimeClient._constraint_target_fields(catalog=directory, **kwargs)[8] == (
        "country~ref~0|policy~definition_pointer~economic_policy|option~definition_member~0"
    )
    with pytest.raises(ValidationError):
        binding(field="option", storage_kind="definition_member", reference_type="policy", value=4097)

    ctx = context()
    template = generated_capability(ctx, "add_policy_command", "CSetPolicyCommand", rows, "country")
    params = tuple(p for p in department_parameters("set_empire_policy") if p.name != "policy_option_key")
    template = template.model_copy(update={
        "tool": template.tool.model_copy(update={"action_type": "set_empire_policy", "parameters": params}),
        "parameter_fields": {"policy_group_key": "policy", "policy_option_index": "option"},
    })
    captured = {}
    store = SimpleNamespace(context=ctx, variant_identity=lambda cap: cap.candidate_id,
        execution_quarantines=set, generated=lambda cap: captured.update({cap.candidate_id: cap}),
        get=captured.__getitem__)
    provider = SimpleNamespace(store=store, constraint_codec_gap=lambda _: None)
    target = {"policy_group_key": "economic_policy", "policy_option_key": "economic_policy_military", "policy_option_index": 2}
    offer = PhaseTwoCapabilityProvider._bind_variant(provider, template, country_id=0, target=target)
    assert offer.target == target
    assert offer.bindings[-1] == rows[-1].model_copy(update={"value": 2})
    assert NativeRuntimeClient._constraint_target_fields(
        catalog=directory, **{**kwargs, "bindings": offer.bindings})[8].endswith("option~definition_member~2")
