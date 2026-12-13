"""Species template author tests; no game process, deployment or acceptance."""
from pathlib import Path
from types import SimpleNamespace
import pytest
from pydantic import ValidationError
from iag.stellaris.execution import species_templates_t378 as actions
from iag.stellaris.state.state_index import WorldStateIndex

TEMPLATE = 0x01000033
TARGET = {"species_id": TEMPLATE}


def fixture(refs=f"{TEMPLATE}", *, owned="51", other=f"{TEMPLATE}", db=True, extra="", actor=True):
    country = f'0={{species_templates_ref={{{refs}}} owned_species_refs={{{owned}}} {extra}}}' if actor else ""
    text = f'''date="2215.01.01"
country={{
 {country}
 7={{species_templates_ref={{{other}}}}}
}}
species_db={{
 {TEMPLATE}={'{name={key="Template"} traits={trait="trait_strong"} base_ref=51}' if db else 'none'}
 51={{name={{key="Base"}}}}
}}
'''
    return text.replace("{", "\n{\n").replace("}", "\n}\n")


def saved(text):
    return SimpleNamespace(same_version=True, snapshot=SimpleNamespace(index=WorldStateIndex(text)),
                           visible={"country_id": 0, "snapshot_id": "s1", "game_date": "2215.01.01"})


def receipt(before, after, corrupt=None, date="2215.01.01"):
    proof = actions.basis(actions.DELETE, TARGET, 0, saved(before))
    proof.update(corrupt or {})
    return actions.read_effect(actions.DELETE, TARGET, 0, {
        "name": "after.sav", "sha256": "fixture", "date": date, "gamestate": after,
    }, {"game_date": "2215.01.01", "department_effect_basis": proof})


def test_catalog_join_and_exact_common_binding():
    rows = actions.candidates(actions.DELETE, saved(fixture()))["candidates"]
    assert rows[0]["parameters"] == TARGET
    assert [(b.field, b.reference_type, b.value) for b in actions.bindings(
        actions.DELETE, TARGET, 0, saved(fixture()).snapshot.index)] == [
            ("country", "CCountry", 0), ("species", "CSpecies", TEMPLATE)]


def test_only_actor_template_catalog_defines_a_candidate():
    for text in (fixture(refs="", owned=str(TEMPLATE)), fixture(refs="51"), fixture(db=False)):
        assert actions.candidates(actions.DELETE, saved(text), target=TARGET)["candidates"] == []
        with pytest.raises(ValueError):
            actions.bindings(actions.DELETE, TARGET, 0, saved(text).snapshot.index)
    # Full ref identity; equal low slot is insufficient.
    assert actions.candidates(actions.DELETE, saved(fixture(refs="51")), target=TARGET)["candidates"] == []


@pytest.mark.parametrize("target", [{"species_id": True}, {"species_id": "51"}, {"species_id": -1},
                                    {"species_id": 0xFFFFFFFF}, TARGET | {"other": 1}])
def test_strict_target(target):
    with pytest.raises(ValidationError):
        actions.target_for(actions.DELETE, target)


def test_delete_declares_catalog_removal_not_global_species_destruction():
    after = fixture(refs="", owned=str(TEMPLATE), extra="resources={alloys=999} research={points=55}")
    assert receipt(fixture(), after)["verified"] is True
    assert WorldStateIndex(after).numeric_map("species_db")[TEMPLATE]
    assert receipt(fixture(), fixture(other=""))["verified"] is None


@pytest.mark.parametrize("corrupt", [{"owner": 7}, {"target": {"species_id": 51}},
                                    {"before_game_date": "2200.01.01"}, {"before": None}])
def test_delete_basis_bound_to_actor_target_and_date(corrupt):
    assert receipt(fixture(), fixture(refs=""), corrupt)["verified"] is None


def test_absent_before_actor_missing_after_and_earlier_save_are_unknown():
    assert receipt(fixture(refs=""), fixture(refs=""))["verified"] is None
    assert receipt(fixture(), fixture(refs="", actor=False))["verified"] is None
    assert receipt(fixture(), fixture(refs=""), date="2214.01.01")["verified"] is None


def test_missing_catalog_is_observed_empty_but_malformed_is_unknown():
    after = fixture(refs="").replace("species_templates_ref=", "unrelated_catalog=")
    assert receipt(fixture(), after)["verified"] is True
    malformed = fixture().replace(f"\n{{\n{TEMPLATE}\n}}\n", "bad")
    assert receipt(fixture(), malformed)["verified"] is None


def test_filters_version_and_bounded_scans():
    state = saved(fixture())
    assert actions.candidates(actions.DELETE, state, where={"species_id": TEMPLATE})["candidates"]
    assert actions.candidates(actions.DELETE, state, where={"species_id": 51})["candidates"] == []
    state.same_version = False
    assert actions.candidates(actions.DELETE, state)["candidates"] == []
    with pytest.raises(ValueError):
        actions.candidates(actions.DELETE, saved(fixture()), where={"country_id": 7})
    with pytest.raises(ValueError):
        actions.candidates(actions.DELETE, saved(fixture()), lots=True)


@pytest.mark.parametrize("filename", ["t373_before_1.sav", "t373_after_1.sav"])
def test_retained_real462_country_catalogs(filename):
    from iag.stellaris.execution.save_reconciliation import read_save
    root = next((p for p in Path(__file__).resolve().parents if (p/".ogas-team/neon/T-357").is_dir()), None)
    if root is None:
        pytest.skip("Requires retained project real4.6.2 saves")
    path = root/".ogas-team/theaters/actions/S-11/windows-evidence/t373b15/out"/filename
    save = read_save(path)
    assert 'version="Corona Borealis v4.6.2"' in save["gamestate"][:160]
    index = WorldStateIndex(save["gamestate"])
    assert actions.catalog(index, 0) == []
    state = saved(save["gamestate"])
    state.visible["game_date"] = save["date"]
    assert actions.candidates(actions.DELETE, state)["candidates"] == []
