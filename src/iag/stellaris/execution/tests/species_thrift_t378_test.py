"""Prepared tests for the output-only patch; UNRUN by W8."""
from types import SimpleNamespace
import pytest
from iag.stellaris.execution import species_scope_t378 as actions
from iag.stellaris.state.state_index import WorldStateIndex

COLONY = 0xC0000000
TEMPLATE = 0x01000041
CONFIG = 'class=AVI portrait=avi12 traits={trait=trait_organic} name={key="Fixture"}'


def world(project=None, *, scope_ref=COLONY, planet_owner=0):
    event = "" if project is None else (
        "special_project={id=" + str(project) + " convert_to=" + str(TEMPLATE)
        + " species={{species=51 planet=" + str(scope_ref) + "}}}")
    # Actual writer-style numeric maps: every brace occupies its own line.
    text = f"""date="2215.02.01"
country={{
 0={{owned_species_refs={{51 {TEMPLATE}}} species_templates_ref={{{TEMPLATE}}} events={{{event}}}}}
}}
colony={{
 {COLONY}={{carrier={{type=planet reference=3}} species_refs={{51}}}}
}}
planets={{
 3={{owner={planet_owner} colony={COLONY}}}
}}
species_db={{
 51={{{CONFIG}}}
 {TEMPLATE}={{{CONFIG}}}
}}
"""
    return text.replace("{", "\n{\n").replace("}", "\n}\n")


def saved(text):
    return SimpleNamespace(same_version=True, snapshot=SimpleNamespace(index=WorldStateIndex(text)),
                           visible={"country_id": 0, "snapshot_id": "fixture", "game_date": "2215.02.01"})


@pytest.mark.parametrize("action,field,value", [
    (actions.APPLY, "template_species_id", TEMPLATE),
    (actions.INLINE, "source_species_id", 51),
])
def test_full_colony_reference_reaches_native_selector(action, field, value):
    target = {"source_colony_id": COLONY, "species_id": 51, field: value}
    binding = actions.bindings(action, target, 0, saved(world()).snapshot.index)[-1]
    assert binding.text_value == f"51.{COLONY}"
    assert binding.text_value != "51.3"


def test_typed_reciprocal_actor_join_is_preserved():
    target = {"source_colony_id": COLONY, "species_id": 51, "template_species_id": TEMPLATE}
    with pytest.raises(ValueError):
        actions.bindings(actions.APPLY, target, 0, saved(world(planet_owner=7)).snapshot.index)
    with pytest.raises(ValueError):
        actions.bindings(actions.APPLY, target | {"source_colony_id": 3}, 0, saved(world()).snapshot.index)


def test_project_receipt_uses_serialized_colony_ref_only():
    target = {"source_colony_id": COLONY, "species_id": 51, "template_species_id": TEMPLATE}
    proof = actions.basis(actions.APPLY, target, 0, saved(world()))
    posted = {"game_date": "2215.02.01", "department_effect_basis": proof}
    def receipt(ref):
        return actions.read_effect(actions.APPLY, target, 0, {
            "name": "after.sav", "sha256": "fixture-after", "date": "2215.02.01",
            "gamestate": world(project=7, scope_ref=ref)}, posted)
    assert receipt(COLONY)["verified"] is True
    assert receipt(3)["verified"] is None


def test_existing_project_does_not_confirm_new_submission():
    target = {"source_colony_id": COLONY, "species_id": 51, "template_species_id": TEMPLATE}
    before = world(project=7)
    proof = actions.basis(actions.APPLY, target, 0, saved(before))
    result = actions.read_effect(actions.APPLY, target, 0, {
        "name": "unchanged.sav", "sha256": "same", "date": "2215.02.01", "gamestate": before},
        {"game_date": "2215.02.01", "department_effect_basis": proof})
    assert result["verified"] is None
