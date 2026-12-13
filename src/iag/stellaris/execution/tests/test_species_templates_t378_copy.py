"""Full-template copy author tests using focused and retained save evidence."""
from pathlib import Path
from types import SimpleNamespace
import pytest
from iag.stellaris.execution import species_templates_t378_copy as actions
from iag.stellaris.state.state_index import WorldStateIndex

OLD, NEW = 0x01000041, 0x01000042
SOURCE = 'name_list="HUMAN1" name={key="Human"} plural={key="Humans"} adjective={key="Human"} class="HUM" portrait="human" traits={trait="trait_strong" trait="trait_organic"} gender=not_set'
DIFFERENT = SOURCE.replace("trait_strong", "trait_weak")


def world(catalog="", *, owned="51", after=False, different=False, foreign=False, extra=""):
    text = f'''date="2215.01.01"
country={{
 0={{species_templates_ref={{{catalog}}} owned_species_refs={{{owned}}} {extra}}}
 7={{species_templates_ref={{{NEW if foreign else ''}}} owned_species_refs={{61}}}}
}}
species_db={{
 51={{{SOURCE}}}
 61={{{SOURCE}}}
 {OLD}={{{DIFFERENT}}}
 {NEW}={{{DIFFERENT if different else SOURCE}}}
}}
'''
    return text.replace("{", "\n{\n").replace("}", "\n}\n")


def saved(text):
    return SimpleNamespace(same_version=True, snapshot=SimpleNamespace(index=WorldStateIndex(text)),
                           visible={"country_id": 0, "snapshot_id": "before", "game_date": "2215.01.01"})


def test_update_fallback_actor_where_and_exact_target():
    state = saved(world(str(OLD)))
    target = {"species_id": OLD, "source_species_id": 51}
    page = actions.candidates(actions.UPDATE, state, where={"source_species_id": 51})
    assert [r["parameters"] for r in page["candidates"]] == [target]
    assert not page["truncated"] and not page["scan_truncated"]
    assert page["authority"] == "saved_candidate_requires_current_native_validation"
    assert actions.candidates(actions.UPDATE, state, target=target)["candidates"][0]["parameters"] == target
    assert actions.candidates(actions.UPDATE, state, where={"source_species_id": 61})["candidates"] == []
    assert actions.candidates(actions.UPDATE, state, target=target | {"species_id": NEW})["candidates"] == []


@pytest.mark.parametrize("count,truncated", [(63, False), (64, True)])
def test_update_fallback_retains_filtered_search_frontier(count, truncated):
    # The destination is itself an owned source: count+1 combinations, one unchanged.
    refs = list(range(100, 100+count))
    text = world(str(OLD), owned=" ".join(map(str, refs)))
    text = text.replace("51=", "\n".join(f"{ref}={{{SOURCE}}}" for ref in refs) + "\n51=")
    state = saved(text)
    page = actions.candidates(actions.UPDATE, state, limit=64)
    assert len(page["candidates"]) == count and page["scan_rows"] == 64
    assert page["truncated"] is truncated and page["scan_truncated"] is truncated
    empty = actions.candidates(actions.UPDATE, state, where={"source_species_id": 61}, limit=64)
    assert empty["candidates"] == [] and empty["scan_rows"] == 64
    assert empty["truncated"] is truncated and empty["scan_truncated"] is truncated
    target = {"species_id": OLD, "source_species_id": refs[-1]}
    exact = actions.candidates(actions.UPDATE, state, target=target)
    assert exact["candidates"][0]["parameters"] == target and not exact["truncated"]


def receipt(action, target, before, after, corrupt=None):
    proof = actions.basis(action, target, 0, saved(before))
    proof.update(corrupt or {})
    return actions.read_effect(action, target, 0, {
        "name": "after.sav", "sha256": "fixture", "date": "2215.01.01", "gamestate": after,
    }, {"game_date": "2215.01.01", "department_effect_basis": proof})


def test_create_copies_complete_source_selector_and_never_auto_applies():
    target = {"source_species_id": 51}
    rows = actions.bindings(actions.CREATE, target, 0, saved(world()).snapshot.index)
    assert [(b.field, b.storage_kind, b.value) for b in rows] == [
        ("country", "ref", 0), ("species", "ref", 51), ("template", "native_text_value", 0), ("apply_template", "bool", 0)]
    assert rows[2].text_value == "51"
    assert receipt(actions.CREATE, target, world(), world(str(NEW)))["verified"] is True


def test_update_replaces_catalog_identity_with_new_configuration():
    target = {"species_id": OLD, "source_species_id": 51}
    before = world(str(OLD))
    rows = actions.bindings(actions.UPDATE, target, 0, saved(before).snapshot.index)
    assert rows[1].value == OLD and rows[2].text_value == "51"
    assert receipt(actions.UPDATE, target, before, world(str(NEW)))["verified"] is True
    assert receipt(actions.UPDATE, target, before, world(f"{OLD} {NEW}"))["verified"] is None


@pytest.mark.parametrize("after", [world(), world(str(NEW), different=True), world(foreign=True)])
def test_absent_partial_or_foreign_new_configuration_does_not_confirm(after):
    assert receipt(actions.CREATE, {"source_species_id": 51}, world(), after)["verified"] is None


def test_old_matching_template_is_not_a_new_creation_and_other_changes_are_irrelevant():
    target = {"source_species_id": 51}
    before = world(str(NEW))
    assert receipt(actions.CREATE, target, before, before)["verified"] is None
    after = world(f"{OLD} {NEW}", extra="resources={minerals=999} research={points=77}")
    assert receipt(actions.CREATE, target, world(), after)["verified"] is True


@pytest.mark.parametrize("action,target", [
    (actions.CREATE, {"source_species_id": 61}),
    (actions.UPDATE, {"source_species_id": 51, "species_id": 51}),
    (actions.UPDATE, {"source_species_id": 51, "species_id": NEW}),
])
def test_only_current_owned_source_and_template_destination(action, target):
    with pytest.raises(ValueError):
        actions.bindings(action, target, 0, saved(world(str(OLD))).snapshot.index)


@pytest.mark.parametrize("corrupt", [{"owner": 7}, {"target": {"source_species_id": 61}},
                                    {"before_game_date": "2200.01.01"}, {"before": None}])
def test_basis_is_actor_target_date_bound(corrupt):
    assert receipt(actions.CREATE, {"source_species_id": 51}, world(), world(str(NEW)), corrupt)["verified"] is None


def test_candidate_contracts_and_config_order():
    assert actions.candidates(actions.CREATE, saved(world()), where={"source_species_id": 51})["candidates"][0]["parameters"] == {"source_species_id": 51}
    assert actions.candidates(actions.UPDATE, saved(world(str(OLD))), limit=1)["candidates"]
    assert actions.configuration(SOURCE) == actions.configuration(SOURCE.replace(
        'trait="trait_strong" trait="trait_organic"', 'trait="trait_organic" trait="trait_strong"'))
    with pytest.raises(ValueError):
        actions.target_for(actions.CREATE, {"source_species_id": True})
    with pytest.raises(ValueError):
        actions.target_for(actions.CREATE, {"source_species_id": 51, "traits": []})


@pytest.mark.parametrize("name", ["t373_before_1.sav", "t373_after_1.sav"])
def test_real462_source_configuration_and_create_candidate(name):
    from iag.stellaris.execution.save_reconciliation import read_save
    relative = Path(".ogas-team/theaters/actions/S-11/windows-evidence/t373b15/out") / name
    root = next((p for p in Path(__file__).resolve().parents if (p / relative).is_file()), None)
    if root is None:
        pytest.skip("Requires retained real4.6.2 project saves")
    save = read_save(root / relative)
    state = saved(save["gamestate"])
    result = actions.candidates(actions.CREATE, state)
    assert result["candidates"][0]["parameters"] == {"source_species_id": 1996488705}
    config = actions.configuration(state.snapshot.index.numeric_map("species_db")[1996488705])
    assert config["class"] == "HUM" and config["portrait"] == "human" and len(config["traits"]) == 5
    assert actions.candidates(actions.UPDATE, state)["candidates"] == []
