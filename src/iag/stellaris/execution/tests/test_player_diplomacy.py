from types import SimpleNamespace as S

import pytest
from pydantic import ValidationError

from iag.stellaris.execution import action_registry, player_diplomacy as diplo
from iag.stellaris.execution.native_runtime import NativeDiplomaticAcceptance
from iag.stellaris.execution.product_actions import PRODUCT_ACTIONS, WINDOWS_461, WINDOWS_462
from iag.stellaris.state.state_index import WorldStateIndex


STATE = """country=
{
0=
{
relations_manager={
relation={
country=8
contact=yes
communications=yes
}
relation={
country=9
contact=no
}
}
}
8={}
9={}
}
leaders=
{
55=
{
country=0
class="envoy"
}
56=
{
country=8
class="envoy"
}
}
"""


def test_exact_diplomacy_bindings_are_actor_scoped_and_build_pending():
    index = WorldStateIndex(STATE)
    saved = S(snapshot=S(index=index), actor=0)
    action = "propose_diplomatic_action"
    exact = {"proposal": "embassy", "target_country_id": 8}
    candidates = diplo.candidates(action, saved, limit=1, where={"proposal": "embassy"})
    assert [row["parameters"] for row in candidates["candidates"]] == [exact]
    native, = diplo.bindings(action, exact, 0, index)
    assert (native.storage_kind, native.text_value) == ("diplomatic_proposal", "action_embassy.8")
    with pytest.raises(ValueError, match="absent"):
        diplo.bindings(action, {**exact, "target_country_id": 9}, 0, index)
    with pytest.raises(ValidationError, match="Unsupported"):
        action_registry.builtin_action_registry().get(action).validate_target({**exact, "proposal": "declare_war"})

    action = "assign_diplomatic_leader"
    target = {"duty": "improve_relations", "leader_id": 55, "destination_id": 8}
    catalog = S(leader_location={"empire": 4, "assignment_improve_relations": 0, "location_position": 0})
    assert {row.field: row.value for row in diplo.bindings(action, target, 0, index, catalog)} == {
        "leader": 55, "location_type": 4, "location_assignment": 0, "location_position": 0,
        "location_target": 8, "reset_cooldown": 1,
    }
    with pytest.raises(ValueError, match="absent"):
        diplo.bindings(action, {**target, "leader_id": 56}, 0, index, catalog)
    for action, builds in (
        ("propose_diplomatic_action", (WINDOWS_461, WINDOWS_462)),
        ("assign_diplomatic_leader", (WINDOWS_461, WINDOWS_462)),
    ):
        row = PRODUCT_ACTIONS[action]
        assert row.builds == builds
        assert all(row.desktop_qualification_for(build) == "qualification_pending" for build in builds)
        from iag.stellaris.execution.product_actions import authorization_catalog

        for build, expected in ((*[(build, "qualification_pending") for build in builds], ("sha256:" + "0" * 64, "adapter_unsupported"))):
            catalog = authorization_catalog((), (), "adapter_required", None, build_id=build)
            public = next(item for item in catalog["actions"] if item["action_type"] == action)
            assert public["capability"]["qualification"] == expected
            assert public["supported"] is False
        assert row.default_enabled is False and not row.presets

    native, = diplo.bindings("assign_diplomatic_leader", target, 0, index, S(build_id=WINDOWS_462))
    assert (native.storage_kind, native.text_value) == ("diplomacy_variant", "improve_relations.55.8")


def test_462_relation_envoys_need_communications_before_native_quote():
    index = WorldStateIndex(STATE.replace("communications=yes\n", ""))
    saved = S(snapshot=S(index=index), actor=0, visible={"game_version": "Corona Borealis v4.6.2"})
    assignment = "assign_diplomatic_leader"
    assert diplo.candidates(assignment, saved, limit=8)["candidates"] == []
    target = {"duty": "improve_relations", "leader_id": 55, "destination_id": 8}
    with pytest.raises(ValueError, match="absent"):
        diplo.bindings(assignment, target, 0, index, S(build_id=WINDOWS_462))
    assert diplo.candidates("propose_diplomatic_action", saved, limit=1)["candidates"]


def test_agreement_termination_is_separately_authorized_and_reconciles_both_parties():
    action = "end_diplomatic_agreement"
    target = {"agreement": "research_agreement", "target_country_id": 8}
    active = STATE.replace("communications=yes\n", "communications=yes\nresearch_agreement=yes\n").replace(
        "8={}\n", "8={relations_manager={relation={country=0 research_agreement=yes}}}\n")
    ended = active.replace(" research_agreement=yes", "").replace("research_agreement=yes\n", "")
    entry = PRODUCT_ACTIONS[action]
    assert entry.builds == (WINDOWS_462,) and not entry.default_enabled and not entry.presets
    before = S(snapshot=S(index=WorldStateIndex(active)), actor=0)
    after = S(snapshot=S(index=WorldStateIndex(ended)), actor=0)
    assert diplo.candidates(action, before, target=target, limit=1)["candidates"]
    assert not diplo.candidates(action, after, target=target, limit=1)["candidates"]
    [binding] = diplo.bindings(action, target, 0, before.snapshot.index)
    assert binding.text_value == "action_break_research_agreement.8"
    from iag.stellaris.execution.player_diplomacy_receipts import effect_basis
    saved = {"gamestate": ended, "name": "after.sav", "sha256": "after", "date": "2200.01.01"}
    posted = {"game_date": saved["date"], "department_effect_basis": effect_basis(action, target, 0, before)}
    assert entry.read_effect(target, 0, saved, posted)["effect_stage"] == "agreement_ended"


@pytest.mark.parametrize("score,eligible", [(42, False), (-45, True)])
def test_diplomatic_quote_does_not_equate_score_with_eligibility(score, eligible):
    validation = S(native_is_valid=eligible, native_reason="Requires Positive Relations OR 20 Trust",
                   native_diplomatic_acceptance=NativeDiplomaticAcceptance(total=score, factors="Trust: +20\n"),
                   reason="native_predicate")
    output = diplo.quote("propose_diplomatic_action", {"proposal": "research_agreement"}, validation)
    assert output["eligible"] is eligible
    assert output["acceptance"] == {"status": "current_engine", "total": score, "factors": ["Trust: +20"]}
    assert output["eligibility_reason"] == (None if eligible else validation.native_reason)
    assert diplo.quote("propose_diplomatic_action", {"proposal": "close_borders"}, validation)["acceptance"] == {
        "status": "not_applicable", "total": None, "factors": []}
