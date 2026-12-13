"""Parent runs after applying T-378.24 patch; not executed by this worker."""
import pytest
from pydantic import ValidationError

from iag.stellaris.execution.action_registry import builtin_action_registry
from iag.stellaris.execution.council_governance_t378 import COMMANDS
from iag.stellaris.execution.council_governance_t378_integration import BUILD, PAIR_ACTOR
from iag.stellaris.execution.native_capabilities import (
    NativeCapabilityContext, actor_transport_supports, generated_capability,
)
from iag.stellaris.execution.native_runtime import NativeProbeBinding as B
from iag.stellaris.execution.native_runtime import NativeRecoveredCapabilityTransport
from iag.stellaris.execution.product_actions import PRODUCT_ACTIONS, hook

TARGETS = {
    "unlock_council_position": {"council_position_type": "councilor_beacon_of_liberty"},
    "add_council_position": {"council_position_id": 0x03000015, "leader_id": 0x02000034},
    "select_leader_trait": {"leader_id": 0x02000034, "trait_key": "leader_trait_adaptable"},
}


def context(build=BUILD):
    return NativeCapabilityContext(build_id=build, sdk_fingerprint="a"*64,
        process_id=10, process_start_ticks="100", world_identity=20, instance_id=30, country_id=0)


def pair():
    return (B(field="council_position", storage_kind="ref", reference_type="CCouncilPosition", value=0x03000015),
            B(field="leader", storage_kind="ref", reference_type="CLeader", value=0x02000034))


def capability(*, ctx=None, command="add_to_council_command", cls="CAddToCouncilCommand",
               bindings=None, selector=PAIR_ACTOR, actor=0):
    return generated_capability(ctx or context(), command, cls,
        pair() if bindings is None else bindings, selector, actor_country_id=actor)


@pytest.mark.parametrize("action,target", TARGETS.items())
def test_product_strict_contract_default_off_and_unknown_quote(action, target):
    entry = PRODUCT_ACTIONS[action]
    assert entry.command == COMMANDS[action] and entry.route == "windows_department"
    assert entry.role == "economy" and entry.builds == (BUILD,)
    assert not entry.default_enabled and entry.presets == ()
    assert entry.desktop_evidence_builds == entry.desktop_quote_verified_builds == ()
    assert entry.native_resource_quote and entry.desktop_quote_totals_pending
    assert entry.desktop_price_evidence_pending
    assert builtin_action_registry().get(action).validate_target(target).model_dump(mode="json") == target
    with pytest.raises(ValidationError):
        builtin_action_registry().get(action).validate_target({**target, "country_id": 7})
    assert {p.name for p in hook(entry.parameters)(action)} == target.keys()
    for callback in (entry.candidate_source, entry.binding_builder, entry.effect_basis, entry.effect_reader):
        assert callback.startswith("iag.stellaris.execution.council_governance_t378:")


def test_pair_reuses_canonical_roles_and_transport_requires_both_types():
    cap = capability()
    assert cap.actor_country_id == 0 and cap.actor_field == PAIR_ACTOR
    transport = NativeRecoveredCapabilityTransport(
        sdk_fingerprint="a"*64, command_count=364, validation_action="validate_recovered_command",
        submission_action="post_recovered_candidate", game_thread="CGameIdler",
        candidate_bound=True, single_player_only=True,
        actor_binding="command_parameter_or_object_country",
        object_role_types=("CCouncilPosition.owned", "CLeader.owned"))
    assert actor_transport_supports(cap, transport)
    assert not actor_transport_supports(cap, transport.model_copy(update={
        "object_role_types": ("CCouncilPosition.owned",)}))
    assert not actor_transport_supports(cap, transport.model_copy(update={
        "object_role_types": ("CLeader.owned",)}))
    assert PRODUCT_ACTIONS["add_council_position"].actor_field == PAIR_ACTOR
    assert PRODUCT_ACTIONS["unlock_council_position"].actor_field == "country"
    assert PRODUCT_ACTIONS["select_leader_trait"].actor_field == "country"


@pytest.mark.parametrize("kwargs", [
    {"ctx": context("sha256:"+"b"*64)},
    {"command": "another_command"},
    {"cls": "AnotherClass"},
    {"bindings": pair()[:1]},
    {"bindings": pair()[1:]},
    {"bindings": (pair()[0], pair()[0])},
    {"bindings": (pair()[0], pair()[1].model_copy(update={"reference_type": "CFleet"}))},
    {"bindings": (pair()[0], pair()[1].model_copy(update={"value": 0xFFFFFFFF}))},
    {"selector": "object_roles.owned.council_position"},
    {"selector": "object_roles.owned.leader"},
    {"selector": "object_roles.controlled.council_position:owned.leader"},
    {"selector": "object_roles.owned.leader:owned.council_position"},
    {"actor": None},
])
def test_pair_admission_does_not_create_generic_actor_fallback(kwargs):
    with pytest.raises(ValueError):
        capability(**kwargs)


def test_original_assignment_and_previous_five_interfaces_are_preserved():
    assert PRODUCT_ACTIONS["assign_council_leader"].command == "assign_leader_command"
    assert PRODUCT_ACTIONS["assign_council_leader"].actor_field == "object_country.leader"
    expected = {"select_council_agenda": "set_council_agenda_command",
                "launch_council_agenda": "finish_agenda_command",
                "launch_council_agenda_early": "early_finish_agenda_command",
                "ascend_colony": "increase_planetary_ascension_tier",
                "set_situation_approach": "set_situation_approach_command"}
    assert {key: PRODUCT_ACTIONS[key].command for key in expected} == expected
