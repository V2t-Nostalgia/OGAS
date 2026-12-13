"""Cross-family transport and ordinary capability integration regressions."""
from types import SimpleNamespace
import pytest

from iag.stellaris.execution.navigation_actions_t378 import parameters
from iag.stellaris.execution.native_runtime import NativeRuntimeError, NativeRuntimeParameter, NativeProbeBinding
from iag.stellaris.execution.native_capabilities import (
    NativeCapabilityContext, generated_capability, actor_transport_supports,
)
from iag.stellaris.execution.navigation_actions_t378_integration import BUILD, ACTOR


def test_coordinate_and_automation_codecs_preserve_existing_civic_encoding():
    coords = {p.name: p for p in parameters("move_fleet_to_coordinate")}
    assert coords["x"].encode(1.25) == "1.25"
    for invalid in (True, "1.25", float("inf"), float("nan")):
        with pytest.raises(NativeRuntimeError):
            coords["x"].encode(invalid)
    keys = {p.name: p for p in parameters("set_fleet_automation")}["keys"]
    assert keys.encode(["AUTOMATION_SURVEY", "AUTOMATION_EXPLORE"]) == "AUTOMATION_SURVEY,AUTOMATION_EXPLORE"
    assert keys.encode([]) == ""
    with pytest.raises(NativeRuntimeError):
        keys.encode(["a,b"])
    civic = NativeRuntimeParameter(name="civic_keys", type="string_array", required=True,
        description="Complete civic set", maximum_items=16, maximum_length=512)
    assert civic.encode(["civic_a", "civic_b"]) == "civ1|civic_a,civic_b"
    assert civic.encode([]) == "civ1|"


def capability(build=BUILD, reference_type="CFleet"):
    context = NativeCapabilityContext(build_id=build, sdk_fingerprint="a"*64,
        process_id=1, process_start_ticks="123", world_identity=1,
        instance_id=1, country_id=0)
    return generated_capability(context, "set_force_evasive_pathfinding_command",
        "CSetForceEvasivePathfindingCommand", (
            NativeProbeBinding(field="fleet", storage_kind="ref",
                               reference_type=reference_type, value=100663299),
            NativeProbeBinding(field="value", storage_kind="bool", reference_type="", value=1),
        ), ACTOR, actor_country_id=0)


def test_derived_navigation_actor_uses_existing_controller_transport():
    current = capability()
    assert current.actor_country_id == 0
    transport = SimpleNamespace(actor_binding="command_parameter_or_object_country",
                                object_role_types=("CFleet.controlled",))
    assert actor_transport_supports(current, transport)
    assert not actor_transport_supports(current, None)
    assert not actor_transport_supports(current,
        SimpleNamespace(actor_binding="command_parameter", object_role_types=()))


@pytest.mark.parametrize("changes", [
    {"build": "sha256:" + "b"*64},
    {"reference_type": "CArmy"},
])
def test_navigation_actor_adapter_is_exact_not_a_new_global_role(changes):
    with pytest.raises(ValueError):
        capability(**changes)


def test_navigation_facts_reach_existing_pinned_military_query_without_raw_ast():
    from iag.stellaris.execution.tests.navigation_actions_t378_test import world
    from iag.stellaris.state.player_action_observations_t378 import military_family_observations
    from iag.harness.tests._fixtures import observation
    from iag.harness.tests.test_military_state import session
    from iag.harness.military_state import QUERY

    facts = military_family_observations(SimpleNamespace(index=world(
        "current_order={follow_order={order_id=20 fleet=117440516 attack_when_in_range=yes}}")), 0)
    observed = observation(domains={"military": {"player_action_observations": facts}})
    binding, provider, _ = session(observed)
    response = provider.invoke(session_id="s", country_id="c", name=QUERY, arguments={
        "binding": binding.ref, "queries": [{
            "variable": "$MILITARY_LOGISTICS", "select": ["kind", "details"],
            "where": [{"field": "kind", "op": "eq", "value": "fleet_navigation"}],
        }]})
    assert response["binding"] == binding.ref
    details = response["results"][0]["rows"][0][1]
    assert details["fleet_id"] == 100663299
    assert details["orders"][0]["order_id"] == 20
    assert details["orders"][0]["references"]["fleet"] == 117440516
    assert "fields" not in details["orders"][0]
    assert "properties" not in details
