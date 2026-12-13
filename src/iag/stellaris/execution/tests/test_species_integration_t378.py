"""Shared-chain tests for the parent after applying the species patch."""
from iag.stellaris.execution import product_actions as product
from iag.stellaris.execution.action_registry import builtin_action_registry
from iag.stellaris.execution import windows_department
from iag.stellaris.execution.tests.test_department_actions import TARGETS, _T378_DESKTOP_ACTIONS

ACTIONS = {
    "set_species_rights": {"species_id": 1996488705, "template_species_id": 51},
    "set_default_species_rights": {"template_species_id": 51},
    "reset_species_rights": {"species_id": 51},
    "set_default_species": {"species_id": 51},
    "set_ai_robot_settings": {"can_build_robots": True, "robot_colonies": "0",
                              "robot_colonies_with_free_buildings": "0"},
}


def test_five_rows_use_existing_department_lane_and_default_off():
    registry = builtin_action_registry()
    for action, target in ACTIONS.items():
        row = product.PRODUCT_ACTIONS[action]
        assert row.route == "windows_department" and row.actor_field == "country"
        assert row.builds == (product.WINDOWS_462,) and not row.default_enabled
        assert row.presets == () and row.desktop_evidence_builds == ()
        assert row.desktop_price_evidence_pending and row.desktop_quote_verified_builds == ()
        assert windows_department.COMMANDS[action] == row.command
        assert action in _T378_DESKTOP_ACTIONS and TARGETS[action] == target
        assert registry.get(action).validate_target(target).model_dump(mode="json") == target
        assert {p.name for p in product.hook(row.parameters)(action)} == target.keys()


def test_copy_semantics_do_not_expose_arbitrary_right_keys():
    row = product.PRODUCT_ACTIONS["set_species_rights"]
    assert "整套当前权利" in row.description_zh
    assert set(row.parameter_schema["properties"]) == {"species_id", "template_species_id"}
    assert set(product.PRODUCT_ACTIONS["set_default_species_rights"].parameter_schema["properties"]) == {
        "template_species_id"}
