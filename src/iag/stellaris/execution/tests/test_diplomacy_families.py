from types import SimpleNamespace as Namespace

import pytest

from iag.stellaris.execution import diplomacy_families as family
from iag.stellaris.execution.action_registry import builtin_action_registry
from iag.stellaris.execution.product_actions import PRODUCT_ACTIONS, WINDOWS_462
from iag.stellaris.state.state_index import WorldStateIndex


def state(*, proposal="", queue="", fed=""):
    return WorldStateIndex(f"""
country={{
0={{}}
8={{incoming_actions={{ {proposal} }}}}
9={{}}
}}
federation={{ {fed} }}
galactic_community={{ members={{ 0 8 }} proposed={{ {"41" if queue else ""} }} }}
resolution={{ {queue} }}
""")


def target(action, raw):
    return builtin_action_registry().get(action).validate_target(raw).model_dump(mode="json")


@pytest.mark.parametrize(("variant", "selector"), [
    (None, "none.4294967295"), ({"kind": "country", "id": 8}, "country.8"),
    ({"kind": "ideology", "id": 41}, "ideology.41"),
])
def test_resolution_binding_keeps_the_typed_target(variant, selector):
    action = family.RESOLUTION
    exact = target(action, {"definition": "resolution_test", "target": variant})
    binding, = family.bindings(action, exact, 0, state())
    assert binding.storage_kind == "diplomacy_variant"
    assert binding.text_value == f"resolution_test.{selector}"
    with pytest.raises(ValueError, match="current saved player scope"):
        family.bindings(action, exact, 9, state())


def test_federation_create_and_join_use_distinct_actions_with_exact_membership():
    create = target("create_federation", {"recipient_country_id": 8})
    join = target("join_federation", {"recipient_country_id": 8, "federation_id": 4})
    federated = state(fed="4={ members={ 8 9 } }")
    assert family.bindings("create_federation", create, 0, state())[0].text_value == (
        "federation_create.8.default_federation")
    assert family.bindings("join_federation", join, 0, federated)[0].text_value == "federation_join.8.4"
    for action, exact, index in (("create_federation", create, federated), ("join_federation", join, state())):
        with pytest.raises(ValueError, match="current saved player scope"):
            family.bindings(action, exact, 0, index)


def test_untargeted_proposal_needs_actor_queue_identity_and_initial_stance():
    exact = {"definition": "resolution_test", "target": None}
    for proposer, stance, data, expected in (
        (0, 0, "", {"41": "support"}), (8, 0, "", {}), (0, 8, "", {}),
        (0, 0, "actual_target={ type=country reference=8 }", {}),
    ):
        index = state(queue=f"41={{ country={proposer} type=resolution_test supporters={{ {stance} }} {data} }}")
        assert family._resolutions(index, exact, 0) == expected


@pytest.mark.parametrize("kind", ["country", "ideology"])
def test_targeted_proposal_requires_matching_saved_union_variant(kind):
    exact = {"definition": "resolution_test", "target": {"kind": kind, "id": 8}}
    other = "ideology" if kind == "country" else "country"
    for block, expected in (
        (f"actual_target={{ type={kind} reference=8 }}", {"41": "support"}),
        (f"actual_target={{ type={other} reference=8 }}", {}),
        (f"actual_target={{ type={kind} reference=9 }}", {}),
        ("actual_target={ reference=8 }", {}),
        (f"target={{ type={kind} reference=8 }}", {}),
        ("", {}),
    ):
        index = state(queue=f"41={{ country=0 type=resolution_test supporters={{ 0 }} {block} }}")
        assert family._resolutions(index, exact, 0) == expected
    basis = family.effect_basis(family.RESOLUTION, exact, 0, Namespace(snapshot=Namespace(index=state())))
    assert basis["before"] == {}


def test_federation_actions_stay_off_until_evidence_and_authorization():
    for action in ("create_federation", "join_federation", family.RESOLUTION, "invite_to_federation",
                   "kick_from_federation", "propose_federation_law", "leave_federation"):
        entry = PRODUCT_ACTIONS[action]
        assert entry.desktop_qualification_for(WINDOWS_462) == "qualification_pending"
        assert not entry.default_enabled and not entry.presets


def test_federation_law_vote_is_pinned_to_proposer_and_member_recipient():
    exact = {"federation_id": 0, "law": "fleet_contribution_medium"}
    proposal = ("proposed_actions={{action_vote_for_federation_law={id=1773838270466 actor=16777218 "
                "recipient=0 law=fleet_contribution_medium waiting_for_vote=yes timeout=2273.03.13}}}")
    for original, replacement, expected in (
        ("recipient=0", "recipient=0", {"1773838270466": "yes"}),
        ("recipient=0", "recipient=8", {}),
        ("waiting_for_vote=yes", "waiting_for_vote=no", {}),
    ):
        tables = {"country": {16777218: proposal.replace(original, replacement)},
                  "federation": {0: "leader=16777218 members={0 16777218 37}"}}
        index = Namespace(optional_numeric_map=tables.get)
        assert family._pending(index, "propose_federation_law", exact, 16777218) == expected


def test_federation_law_uses_the_saved_leader_and_full_federation_reference():
    exact = {"federation_id": 16777216, "law": "succession_term_years_10"}
    index = state(fed="16777216={ members={ 0 8 } leader=8 }")
    binding, = family.bindings("propose_federation_law", exact, 0, index)
    assert binding.text_value == "federation_law.8.succession_term_years_10"
    with pytest.raises(ValueError, match="current saved player scope"):
        family.bindings("propose_federation_law", {**exact, "federation_id": 0}, 0, index)


def test_nonpresident_departure_binds_the_current_president_and_full_federation_id():
    action = "leave_federation"
    exact = {"federation_id": 16777216}
    index = state(fed="16777216={ members={ 0 8 } leader=8 }")
    binding, = family.bindings(action, exact, 0, index)
    assert binding.text_value == "federation_leave.8.16777216"
    with pytest.raises(ValueError, match="current saved player scope"):
        family.bindings(action, exact, 8, index)
