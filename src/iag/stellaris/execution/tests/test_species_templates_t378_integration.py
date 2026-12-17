"""Parent serial checks after adopting donors and applying the shared patch."""
from types import SimpleNamespace as S

import pytest
from pydantic import ValidationError

from iag.stellaris.execution import windows_department as department
from iag.stellaris.execution.action_registry import builtin_action_registry
from iag.stellaris.execution.native_runtime import NativeRuntimeTool
from iag.stellaris.execution.native_windows import windows_constraint_actions
from iag.stellaris.execution.product_actions import PRODUCT_ACTIONS, WINDOWS_462, hook

TARGETS = {
    "delete_species_template": {"species_id": 16777281},
    "create_species_template": {"source_species_id": 1996488705},
    "update_species_template": {"source_species_id": 1996488705, "species_id": 16777281},
    "apply_species_template": {"source_colony_id": 3221225472, "species_id": 1996488705,
                               "template_species_id": 16777281},
    "create_and_apply_species_template": {"source_colony_id": 3221225472, "species_id": 1996488705,
                                          "source_species_id": 1996488705},
    # Contract shape only. This ordinary species is not an uplift eligibility claim.
    "uplift_species": {"source_colony_id": 3221225472, "species_id": 1996488705},
}
COMMANDS = {
    "delete_species_template": "delete_species_mod_template_command",
    "create_species_template": "create_species_mod_template_command",
    "update_species_template": "update_species_mod_template_command",
    "apply_species_template": "create_species_mod_special_project",
    "create_and_apply_species_template": "create_species_mod_and_start_special_project",
    "uplift_species": "begin_uplifting_command",
}


def full_catalog():
    # Exercise the real complete Windows constructor. No patched tool model,
    # filtered action table, Native client or parameter-order workaround.
    provider = S(context={"platform": "windows-x64"},
                 store=S(context=S(build_id=WINDOWS_462), contracts=lambda: ()))
    return department.tools(provider)


def test_real_windows_department_tools_constructs_the_entire_current_directory():
    tools = full_catalog()
    expected = {a for a, entry in windows_constraint_actions().items() if WINDOWS_462 in entry.builds}
    assert {tool.action_type for tool in tools} == expected
    assert len(tools) == len(expected)
    assert set(TARGETS) <= expected
    for tool in tools:
        # NativeRuntimeTool itself enforces this during full_catalog().
        # Preserve its exact guard; do not relax it to accept reordered inputs.
        assert all(left.required or not right.required for left, right in zip(tool.parameters, tool.parameters[1:]))
        assert NativeRuntimeTool.model_validate(tool.model_dump(mode="python")) == tool
    assert all(tool.verification_state == "build_validation_pending" for tool in tools)


def test_optional_growth_stage_stays_last_and_guard_still_rejects_bad_order():
    growth_tools = [tool for tool in full_catalog()
                    if any(p.name == "growth_stage" for p in tool.parameters)]
    assert growth_tools
    for tool in growth_tools:
        assert tool.parameters[-1].name == "growth_stage"
        assert not tool.parameters[-1].required
        assert any(p.required for p in tool.parameters)
        bad = tool.model_dump(mode="python")
        bad["parameters"] = (bad["parameters"][-1], *bad["parameters"][:-1])
        with pytest.raises(ValidationError, match="Optional runtime parameters must follow required ones"):
            NativeRuntimeTool.model_validate(bad)


@pytest.mark.parametrize("action,target", TARGETS.items())
def test_six_product_rows_strict_targets_default_off_and_declared_hooks(action, target):
    entry = PRODUCT_ACTIONS[action]
    assert entry.command == COMMANDS[action] and entry.route == "windows_department"
    assert entry.role == "economy" and entry.actor_field == "country"
    assert entry.builds == (WINDOWS_462,) and entry.presets == ()
    assert not entry.default_enabled and entry.managed_migrated
    assert entry.desktop_evidence_builds == entry.desktop_quote_verified_builds == ()
    assert entry.desktop_price_evidence_pending and entry.desktop_quote_totals_pending
    assert entry.native_resource_quote
    spec = builtin_action_registry().get(action)
    assert spec.validate_target(target).model_dump(mode="json") == target
    for extra in ({"country_id": 7}, {"event_id": 1}, {"raw_template": "bytes"}):
        with pytest.raises(ValidationError):
            spec.validate_target({**target, **extra})
    parameters = hook(entry.parameters)(action)
    assert {p.name for p in parameters} == target.keys()
    assert all(p.required for p in parameters)
    assert "species_" in entry.effect_reader and entry.effect_reader.endswith(":read_effect")
    assert entry.effect_basis.endswith(":basis") and entry.binding_builder.endswith(":bindings")


def test_full_catalog_contains_six_exact_parameter_contracts_and_distinct_intents():
    tools = {tool.action_type: tool for tool in full_catalog()}
    for action, target in TARGETS.items():
        assert {p.name for p in tools[action].parameters} == target.keys()
        assert tools[action].candidate_validation_required
        assert tools[action].verification_scope == department.scope_for(action)
    assert PRODUCT_ACTIONS["create_species_template"].binding_builder.startswith(
        "iag.stellaris.execution.species_templates_t378_copy:")
    assert PRODUCT_ACTIONS["create_and_apply_species_template"].binding_builder.startswith(
        "iag.stellaris.execution.species_scope_t378:")
    assert "项目" in PRODUCT_ACTIONS["uplift_species"].name_zh
