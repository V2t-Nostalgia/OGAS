"""Parent-run shared contract checks after applying the frozen-source patch."""
from iag.stellaris.execution import product_actions as product
from iag.stellaris.execution.action_registry import builtin_action_registry
from iag.stellaris.execution import windows_department
from iag.stellaris.execution.tests.test_department_actions import TARGETS, _T378_DESKTOP_ACTIONS
from iag.stellaris.execution.governance_local_t378_targets import COMMANDS


def test_nine_rows_are_default_off_and_use_existing_economy_department_lane():
    registry = builtin_action_registry()
    for action, command in COMMANDS.items():
        row = product.PRODUCT_ACTIONS[action]
        assert row.route == "windows_department" and row.role == "economy"
        assert not row.default_enabled and row.presets == ()
        assert row.builds == (product.WINDOWS_462,)
        assert row.desktop_evidence_builds == () and row.desktop_quote_verified_builds == ()
        assert row.native_resource_quote and row.desktop_price_evidence_pending
        assert row.command == command == windows_department.COMMANDS[action]
        assert action in TARGETS and action in _T378_DESKTOP_ACTIONS
        target = registry.get(action).validate_target(TARGETS[action]).model_dump(mode="json")
        assert target == TARGETS[action]
        parameters = product.hook(row.parameters)(action)
        assert {p.name for p in parameters} == target.keys()
        assert all(p.required for p in parameters)


def test_actor_and_destructive_semantics_are_exact():
    rows = product.PRODUCT_ACTIONS
    assert rows["set_pending_colony_designation"].actor_field == "object_roles.owned.ship"
    assert rows["delete_sector"].declared_risk == "destructive_state_change"
    for action in COMMANDS:
        assert rows[action].semantic_family == "local_governance"
        assert rows[action].semantic_candidate_filters
        if action != "set_pending_colony_designation":
            assert rows[action].actor_field == "country"
