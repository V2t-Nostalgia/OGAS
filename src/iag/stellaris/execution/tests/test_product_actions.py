from dataclasses import replace
from types import SimpleNamespace as S
from pathlib import Path
import importlib.util
import json

import pytest
from iag.stellaris.execution import product_actions as p
from iag.stellaris.execution import windows_department as d
from iag.stellaris.execution.department_actions import department_parameters, windows_ship_bindings
from iag.stellaris.execution.native_windows import windows_sdk
from iag.stellaris.execution.save_reconciliation import EFFECT_READERS


@pytest.mark.parametrize("language", ["zh-CN", "en"])
def test_462_development_targets_appear_once_in_the_owning_department_without_a_grant(language):
    from iag.platform.native_composition import DESKTOP_ROLES

    actions = {"dismantle_starbase_component", "set_home_base", "add_fleet_template_ship",
               "remove_fleet_template_ship", "overwrite_fleet_template", "store_specimen",
               "activate_relic", "create_fleet", "transfer_ships", "disband_fleet",
               "artifact_action", "retrofit_template_design", "unlock_exhibit"}
    catalog = p.authorization_catalog(actions, (), None, True, language, build_id=p.WINDOWS_462,
                                      edition_actions=(), development_actions=actions)
    offered = [(group["department"], row) for group in catalog["groups"] for row in group["actions"]
               if row["action_type"] in actions]
    assert len(offered) == len(actions) and {row["action_type"] for _, row in offered} == actions
    for role, row in offered:
        name = row["action_type"]
        desc = p.PRODUCT_ACTIONS[name]
        assert role == desc.role == DESKTOP_ROLES[name]
        assert row["name"] == row["text"][language]["name"]
        assert row["capability"]["qualification"] == "development_build"
        assert row["supported"] and not row["granted"] and not row["default_enabled"]
        assert desc.inspection_tool == "inspect_native_instances" and name in EFFECT_READERS


def test_catalog_is_default_off_and_presets_cannot_create_support():
    before=p.authorization_catalog({"start_research","market_sell_resource"},set(),None,True,"zh-CN")
    assert all(not row["granted"] and not row["default_enabled"] for row in before["actions"])
    assert before["presets"][0]["action_types"]==["start_research"]
    assert before["presets"][2]["action_types"]==["start_research","market_sell_resource"]
    assert all(not x["applied"] for x in before["presets"])
    assert len(before["groups"])==3
    assert {row["action_type"] for row in before["actions"]} == {
        action for action, entry in p.PRODUCT_ACTIONS.items() if entry.builds and entry.category_catalog is None
    }  # Event transport is informational; category grants stay separate.
    assert {r["action_type"] for g in before["groups"] for r in g["actions"]} == {
        action for action, entry in p.PRODUCT_ACTIONS.items() if not entry.desktop_hide_until_supported
    }
    off=next(x for x in before["actions"] if x["action_type"]=="market_sell_resource")
    assert off["name"]==off["label"]=="市场卖出" and off["status"]=="off"
    unsupported=next(x for x in before["actions"] if x["action_type"]=="merge_fleets")
    assert unsupported["status"]=="unsupported" and unsupported["reason"]=="edition_action_unavailable"


def test_catalog_shows_evidence_for_the_exact_build_without_granting_access():
    edition = {"start_research", "build_building", "move_fleet"}
    catalog = p.authorization_catalog(edition, (), None, True, build_id=p.WINDOWS_460)
    rows = {row["action_type"]: row for group in catalog["groups"] for row in group["actions"]}
    assert {action for action, row in rows.items() if row["supported"]} == edition
    qualifications = {action: row["capability"]["qualification"] for action, row in rows.items()}
    assert qualifications["start_research"] == "edition"
    assert qualifications["select_event_option"] == "read_only"
    assert {action for action, state in qualifications.items() if state == "native_validation"} == {
        "hire_commander", "dismiss_commander",
    }
    assert list(qualifications.values()).count("test_instance_save_confirmed") == 29
    assert {action for action, row in rows.items() if row["capability"]["quote_totals_pending"]} == {
        "build_mining_station", "build_research_station",
        "upgrade_fleet", "reinforce_selected_fleet", "excavate_archaeological_site",
        "repair_fleet", "return_fleet_to_base", "research_anomaly",
        "start_special_project", "assign_special_project",
    }
    preview = {action for action, entry in p.PRODUCT_ACTIONS.items() if entry.desktop_hide_until_supported}
    diplomacy = {"propose_diplomatic_action", "assign_diplomatic_leader"}
    assert diplomacy <= preview
    price_preview = {action for action in preview if p.PRODUCT_ACTIONS[action].desktop_price_evidence_pending}
    assert preview.isdisjoint(rows)
    assert {row["action_type"] for row in catalog["actions"] if row["capability"].get("price_evidence_pending")} == {a for a in price_preview if p.WINDOWS_460 in p.PRODUCT_ACTIONS[a].builds}
    current = p.authorization_catalog(edition, (), None, True, build_id=p.WINDOWS_461)
    assert {row['action_type'] for row in current['actions'] if row['capability'].get('price_evidence_pending')} == {
        a for a in price_preview if p.WINDOWS_461 in p.PRODUCT_ACTIONS[a].builds}
    assert diplomacy.isdisjoint({row["action_type"] for group in current["groups"] for row in group["actions"]})
    enabled = p.authorization_catalog(edition | {a for a in price_preview if p.WINDOWS_460 in p.PRODUCT_ACTIONS[a].builds}, (), None, True, build_id=p.WINDOWS_460,
                                      edition_actions=edition)
    for group in enabled["groups"]:
        for row in group["actions"]:
            if row["action_type"] in price_preview and p.WINDOWS_460 in p.PRODUCT_ACTIONS[row["action_type"]].builds:
                assert row["role"] == group["department"]
                assert row["supported"] and not row["granted"]
                assert row["capability"]["qualification"] == "test_instance_save_confirmed"
    older = p.authorization_catalog(edition, (), None, True, build_id="sha256:different")
    assert {row["capability"]["qualification"] for row in older["actions"]} == {
        "edition", "adapter_unsupported",
    }
    pending_diplomacy = {
        "assign_diplomatic_leader", "propose_diplomatic_action",
        "set_galactic_proposal_stance", "withdraw_galactic_proposal",
    }
    view = p.authorization_catalog(edition, (), None, True, build_id=p.WINDOWS_461)
    diplomatic = [row for row in view["actions"] if row["action_type"] in pending_diplomacy]
    assert {row["action_type"] for row in diplomatic} == pending_diplomacy
    assert all(row["capability"]["qualification"] == "qualification_pending"
               and not row["supported"] and not row["granted"] for row in diplomatic)


def test_new_patch_descriptions_do_not_inherit_previous_build_save_evidence():
    assert p.WINDOWS_461 in p.PRODUCT_ACTIONS['market_sell_resource'].builds
    view = p.authorization_catalog({'market_sell_resource'}, (), None, True,
                                   build_id=p.WINDOWS_461, edition_actions=())
    row = next(row for row in view['actions'] if row['action_type']=='market_sell_resource')
    assert row['capability']['qualification']=='qualification_pending'
    assert row['supported'] and not row['granted'] and not row['default_enabled']
    assert any(command['name']=='market_sell_resource_command'
               for command in windows_sdk(p.WINDOWS_461)['commands'])


@pytest.mark.parametrize("reason,paused,expected",[(None,True,"ready"),(None,False,"waiting_for_pause"),
                                                   ("multiplayer_locked",True,"blocked")])
def test_authorization_status_does_not_expand_grants(reason,paused,expected):
    view=p.authorization_catalog({"market_buy_resource"},{"market_buy_resource"},reason,paused)
    row=next(x for x in view["actions"] if x["action_type"]=="market_buy_resource")
    assert row["status"]==expected
    assert row["risk_class"]==p.PRODUCT_ACTIONS["market_buy_resource"].spec.risk_class.value


def test_single_extra_description_drives_catalog_sdk_and_cpp_admission(monkeypatch):
    row=replace(p.PRODUCT_ACTIONS["activate_tradition"],action_type="enable_edict",
                command="enable_edict_command",name_en="Enable edict",native_class="CEnableEdictCommand")
    monkeypatch.setitem(p.PRODUCT_ACTIONS,"enable_edict",row)
    assert "enable_edict" in {a for _,_,aa in p.desktop_applications() for a in aa}
    assert any(c["name"]=="enable_edict_command" for c in windows_sdk(p.WINDOWS_460)["commands"])
    assert not any(c["name"]=="enable_edict_command" for c in windows_sdk("unknown")["commands"])
    assert any(x["action_type"]=="enable_edict" for x in
               p.authorization_catalog({"enable_edict"},set(),None,True)["actions"])
    root=Path(__file__).resolve().parents[5]
    file=root/"services/stellaris_native_runtime/tools/generate_product_actions.py"
    spec=importlib.util.spec_from_file_location("generate_product_actions",file)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    text=module.render()
    assert "enable_edict_command" in text and p.WINDOWS_460 in text
    assert "survey_planet_order" in text and "hire_leader" in text
    assert "select_player_event_option" not in text  # Specialized event lane stays separate.
    managed = sorted(action for action, entry in p.PRODUCT_ACTIONS.items()
                     if entry.managed_migrated and entry.managed_capability_group is None
                     and p.WINDOWS_460 in entry.builds)
    assert "ManagedActions" in text and "AllowsManagedCommand" in text
    managed_text = text.split("AllowsManagedCommand", 1)[1]
    assert 'command == "research_technology_command"' in managed_text
    assert 'command == "add_buildable_to_queue_command"' in managed_text
    assert 'command == "research_session"' not in managed_text
    assert 'command == "construction"' not in managed_text
    assert 'command == "destroy_building_command"' in text.split("AllowsManagedCommand", 1)[1]
    assert 'command == "upgrade_starbase_command"' not in text.split("AllowsManagedCommand", 1)[1]
    assert json.dumps(json.dumps(managed, separators=(",", ":"))) in text


def test_descriptor_hooks_and_settlement_complete():
    from iag.stellaris.execution.native_windows import windows_constraint_actions
    assert set(d.COMMANDS)==set(windows_constraint_actions())
    assert set(d.COMMANDS)=={
        action for action, entry in p.PRODUCT_ACTIONS.items()
        if entry.route in {"windows_department", "native_domain"}
    }
    for action,row in p.PRODUCT_ACTIONS.items():
        assert row.parameter_schema["type"]=="object"
        assert row.name_key and row.description_key and row.risk_class
        assert action in EFFECT_READERS
        if row.route!="legacy":
            for entry in (row.candidate_source,row.parameters,row.binding_builder,row.quote,row.runtime_entry,row.effect_reader,row.effect_basis):
                assert callable(p.hook(entry))
    assert d.scope_for("build_ship")=="windows_department_exact:build_ship"
    assert d.scope_for("activate_tradition")=="windows_department_exact"


def test_family_tables_are_views_and_specs_derive_from_the_same_description():
    from iag.stellaris.execution.expansion_contracts import EXPANSION_ACTIONS
    from iag.stellaris.execution.leader_actions import LEADER_ACTIONS
    for action, row in {**EXPANSION_ACTIONS, **LEADER_ACTIONS}.items():
        assert p.PRODUCT_ACTIONS[action] is row
        assert row.spec.target_model.__name__ == row.semantic_model
        assert row.risk_class == row.declared_risk


def test_default_setter_ship_is_optional_not_an_exemption():
    params=department_parameters("build_ship")
    assert params[-1].name=="source_ship" and not params[-1].required
    assert all(x.required for x in params[:-1])
    assert windows_ship_bindings("build_ship",{"shipyard_starbase_id":0,"design_id":8,"queue":3,"quantity":1})=={
        "queue":3,"buildable":"ship.0.3.8.shipyard"}
    with pytest.raises(ValueError):
        windows_ship_bindings("build_ship",{"shipyard_starbase_id":0,"design_id":8,"quantity":2,"queue":3})
    with pytest.raises(ValueError):
        windows_ship_bindings("build_ship",{"shipyard_starbase_id":0,"design_id":8})


def test_edition_requires_explicit_evidence_and_never_enables_grants():
    with pytest.raises(ValueError): p.edition_features({"market_buy_resource":[]})
    with pytest.raises(KeyError): p.edition_features({"unreviewed_action":["proof"]})
    feature=p.edition_features({"market_buy_resource":["before","after","receipt"]})[0]
    assert feature["authorization"]=={"action_type":"market_buy_resource","role":"economy","default_enabled":False}
    assert feature["level"]=="test_instance"



def test_event_description_keeps_one_transport_and_seven_separate_default_off_grants():
    action = "select_event_option"
    row = p.PRODUCT_ACTIONS[action]
    assert row.authorization_group == "player_event_categories"
    assert len(p.hook(row.category_catalog)((), "en", row.risk_class)) == 7
    assert row.route == "windows_player_events" and row.builds == p.WINDOWS_PLAYER_BUILDS and row.presets == ()
    assert row.application == "event_choices"
    assert callable(p.hook(row.quote)) and callable(p.hook(row.runtime_entry))
    assert action not in d.COMMANDS
    assert [(app, domain) for app, domain, actions in p.desktop_applications() if action in actions] == [("event_choices", "general")]
    assert action not in {r["action_type"] for r in p.authorization_catalog({action}, (), None, True)["actions"]}
    assert p.edition_features({action: ["before", "after", "receipt"]})[0]["level"] == "test_instance"


def test_desktop_grants_keep_every_supported_permission_family_in_its_department():
    supported = {key for key, row in p.PRODUCT_ACTIONS.items() if p.WINDOWS_462 in row.builds}
    catalog = p.authorization_catalog(supported, (), None, True, "zh-CN", build_id=p.WINDOWS_462,
                                      edition_actions=(), development_actions=supported)
    visible = [(row["action_type"], group["department"]) for group in catalog["groups"]
               for row in group["actions"] if row["supported"]]
    expected = [(key, p.PRODUCT_ACTIONS[key].role) for key in supported if not p.PRODUCT_ACTIONS[key].category_catalog]
    assert sorted(visible) == sorted(expected)
    assert ("auto_research", "economy") in visible and ("start_terraforming", "economy") in visible
    assert not any(row["granted"] for row in catalog["actions"])
