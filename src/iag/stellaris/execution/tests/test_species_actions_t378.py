"""T-378.7 author tests: exact actor rights and settings, not gameplay acceptance."""
import os
from pathlib import Path
from string import Template
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from iag.stellaris.execution import species_actions_t378 as actions
from iag.stellaris.state.state_index import WorldStateIndex

NORMAL = dict(zip(actions.RIGHT_FIELDS, (
    "living_standard_normal", "citizenship_full", "military_service_full", "slavery_indentured",
    "purge_displacement", "population_control_no", "colonization_control_no",
    "migration_control_no", "no_integration",
)))
LIMITED = NORMAL | {"citizenship": "citizenship_limited"}
RIGHT_TARGET = {"species_id": 1996488705, "template_species_id": 51}


def rights(fields, species):
    return "species_index=" + str(species) + " " + " ".join(f'{key}="{value}"' for key, value in fields.items())


def fixture(*, primary=LIMITED, other=NORMAL, default=LIMITED, extra="", templates=(80,),
            owned=(1996488705, 51), robot="robot_colonies=0 robot_colonies_with_free_buildings=0",
            remove_other=False, foreign=NORMAL):
    record = "" if remove_other else "{" + rights(other, 51) + "}"
    text = Template('''date="2215.01.01"
country={
  0={owned_species_refs={$owned} species_mod_templates={$templates}
     ai={$robot}
     modules={standard_species_rights_module={enabled=yes
         default={$default} primary={$primary} species_rights={$record}
     }} $extra}
  7={owned_species_refs={61} modules={standard_species_rights_module={
         default={$foreign} primary={$foreign}
     }}}
}
species_db={
  1996488705={name={key="Human"}}
  51={name={key="Neighbor"} base_ref=1996488705}
  61={name={key="Foreign"}}
  80={name={key="Template"}}
}
''').substitute(owned=" ".join(map(str, owned)), templates=" ".join(map(str, templates)), robot=robot,
               default=rights(default, 0), primary=rights(primary, 1996488705), record=record,
               foreign=rights(foreign, 61), extra=extra)
    return text.replace("{", "\n{\n").replace("}", "\n}\n")


def saved(text):
    return SimpleNamespace(same_version=True, snapshot=SimpleNamespace(index=WorldStateIndex(text)),
                           visible={"country_id": 0, "snapshot_id": "s1", "game_date": "2215.01.01"})


def test_actual_a79_nested_species_rights_enable_different_current_bundles():
    from iag.stellaris.execution.save_reconciliation import read_save
    worktree = Path(__file__).resolve().parents[5]
    root = worktree.parents[2] if worktree.parent.name == "worktrees" else worktree
    path = root / ".ogas-team/theaters/actions/S-12/windows-evidence/t378a79/out/t378_before_1.sav"
    source = read_save(path)
    current = saved(source["gamestate"])
    value = actions.state(current.snapshot.index, 0)
    assert value["explicit_rights"][68]["living_standard"] == "living_standard_subsistence"
    assert value["explicit_rights"][70]["living_standard"] == "living_standard_good"
    assert value["explicit_rights"][69]["citizenship"] == "citizenship_limited"
    targets = {
        actions.RIGHTS: {"species_id": 68, "template_species_id": 70},
        actions.DEFAULT_RIGHTS: {"template_species_id": 70},
        actions.RESET: {"species_id": 70},
    }
    for action, target in targets.items():
        assert actions.candidates(action, current, target=target)["candidates"][0]["parameters"] == target
        assert actions.bindings(action, target, 0, current.snapshot.index)


def receipt(action, target, before, after, *, corrupt=None, date="2215.01.01"):
    proof = actions.basis(action, target, 0, saved(before))
    if corrupt:
        proof.update(corrupt)
    return actions.read_effect(action, target, 0, {
        "name": "after.sav", "sha256": "fixture", "date": date, "gamestate": after,
    }, {"game_date": "2215.01.01", "department_effect_basis": proof})


def test_copy_rights_exact_current_bundle_and_selector():
    rows = actions.bindings(actions.RIGHTS, RIGHT_TARGET, 0, WorldStateIndex(fixture()))
    assert [(r.field, r.storage_kind, r.value) for r in rows] == [
        ("country", "ref", 0), ("species", "ref", 1996488705),
        ("species_rights", "native_text_value", 0), ("update_date", "bool", 1),
    ]
    assert rows[2].text_value == "51"
    result = receipt(actions.RIGHTS, RIGHT_TARGET, fixture(), fixture(primary=NORMAL))
    assert result["verified"] is True
    assert result["observed"]["before"]["template_rights"] == NORMAL


def test_default_rights_copy_has_no_species_field():
    target = {"template_species_id": 51}
    rows = actions.bindings(actions.DEFAULT_RIGHTS, target, 0, WorldStateIndex(fixture()))
    assert [r.field for r in rows] == ["country", "species_rights"]
    assert receipt(actions.DEFAULT_RIGHTS, target, fixture(), fixture(default=NORMAL))["verified"] is True


@pytest.mark.parametrize("action,target", [
    (actions.RIGHTS, {"species_id": 61, "template_species_id": 51}),
    (actions.RIGHTS, {"species_id": 1996488705, "template_species_id": 61}),
    (actions.DEFAULT_RIGHTS, {"template_species_id": 61}),
    (actions.RESET, {"species_id": 61}),
    (actions.DEFAULT_SPECIES, {"species_id": 61}),
])
def test_foreign_species_never_become_binding_or_candidate(action, target):
    with pytest.raises(ValueError):
        actions.bindings(action, target, 0, WorldStateIndex(fixture()))
    assert actions.candidates(action, saved(fixture()), target=target)["candidates"] == []


@pytest.mark.parametrize("field,value", [
    ("species_id", True), ("species_id", 0xFFFFFFFF), ("species_id", "51"),
    ("template_species_id", -1), ("template_species_id", None), ("extra_field", 1),
])
def test_strict_target_contract(field, value):
    with pytest.raises(ValidationError):
        actions.target_for(actions.RIGHTS, RIGHT_TARGET | {field: value})


def test_already_effective_does_not_offer_or_confirm_an_old_state():
    before = fixture(primary=NORMAL)
    assert actions.candidates(actions.RIGHTS, saved(before), target=RIGHT_TARGET)["candidates"] == []
    assert receipt(actions.RIGHTS, RIGHT_TARGET, before, before)["verified"] is None


@pytest.mark.parametrize("change", [
    {"owner": 7}, {"target": RIGHT_TARGET | {"species_id": 51}},
    {"before_game_date": "2214.01.01"}, {"before": None},
])
def test_effect_basis_is_bound_to_actor_target_and_date(change):
    assert receipt(actions.RIGHTS, RIGHT_TARGET, fixture(), fixture(primary=NORMAL), corrupt=change)["verified"] is None


def test_partial_bundle_wrong_species_and_wrong_actor_do_not_confirm():
    # Only a different actor or the source changed, not the declared target.
    assert receipt(actions.RIGHTS, RIGHT_TARGET, fixture(), fixture(foreign=LIMITED))["verified"] is None
    partial = fixture(primary=NORMAL | {"military_service": "military_service_limited"})
    assert receipt(actions.RIGHTS, RIGHT_TARGET, fixture(), partial)["verified"] is None
    assert receipt(actions.RIGHTS, RIGHT_TARGET, fixture(), fixture(primary=NORMAL), date="2214.01.01")["verified"] is None


def test_unrelated_changes_and_history_are_outside_the_declared_rights():
    after = fixture(primary=NORMAL, extra='former_citizenship="anything" research={points=70} resources={alloys=999}')
    assert receipt(actions.RIGHTS, RIGHT_TARGET, fixture(), after)["verified"] is True


def test_effect_readers_do_not_parse_unrelated_species_settings():
    malformed_map = fixture(primary=NORMAL, extra="default_species=unrelated")
    assert receipt(actions.RIGHTS, RIGHT_TARGET, fixture(), malformed_map)["verified"] is True
    target = {"can_build_robots": True, "robot_colonies": "0", "robot_colonies_with_free_buildings": "0"}
    after = fixture(robot="can_build_robots=yes robot_colonies=0 robot_colonies_with_free_buildings=0",
                    extra="default_species=unrelated")
    after = after.replace("owned_species_refs=", "unrelated_refs=").replace(
        "standard_species_rights_module=", "unrelated_module=")
    assert receipt(actions.ROBOTS, target, fixture(), after)["verified"] is True


def test_reset_only_exact_nonprimary_configuration_and_default_basis():
    target = {"species_id": 51}
    before = fixture(other=NORMAL, default=LIMITED)
    assert actions.bindings(actions.RESET, target, 0, WorldStateIndex(before))[1].value == 51
    assert receipt(actions.RESET, target, before, fixture(remove_other=True))["verified"] is True
    # Request was specifically reset to the observed default, not an arbitrary
    # third configuration or a new default changed during the same interval.
    assert receipt(actions.RESET, target, before, fixture(other=NORMAL, default=NORMAL))["verified"] is None
    with pytest.raises(ValueError):
        actions.bindings(actions.RESET, {"species_id": 1996488705}, 0, WorldStateIndex(before))


def test_default_species_changes_exact_base_variant_preference():
    target = {"species_id": 51}
    assert actions.bindings(actions.DEFAULT_SPECIES, target, 0, WorldStateIndex(fixture()))[1].reference_type == "CSpecies"
    after = fixture(extra="default_species={1996488705=51}")
    assert receipt(actions.DEFAULT_SPECIES, target, fixture(), after)["verified"] is True
    assert receipt(actions.DEFAULT_SPECIES, target, fixture(), fixture(extra="default_species={61=51}"))["verified"] is None
    assert actions.measure(actions.DEFAULT_SPECIES, target, 0, WorldStateIndex(fixture()))["base_species_id"] == 1996488705


@pytest.mark.parametrize("action", [
    "delete_species_template", "create_species_template", "modify_species_template",
    "apply_species_template", "uplift_species",
])
def test_missing_template_primitives_are_not_registered_or_successful(action):
    with pytest.raises(ValueError, match="species_action_not_implemented"):
        actions.target_for(action, {"species_id": 80})


def test_robot_settings_all_declared_values_match():
    target = {"can_build_robots": True, "robot_colonies": "2.5", "robot_colonies_with_free_buildings": "1"}
    rows = actions.bindings(actions.ROBOTS, target, 0, WorldStateIndex(fixture()))
    assert [(r.field, r.storage_kind, r.value) for r in rows[1:]] == [
        ("can_build_robots", "bool", 1), ("robot_colonies", "i64", 250000),
        ("robot_colonies_with_free_buildings", "i64", 100000),
    ]
    after = fixture(robot="can_build_robots=yes robot_colonies=2.50000 robot_colonies_with_free_buildings=1")
    assert receipt(actions.ROBOTS, target, fixture(), after)["verified"] is True
    wrong = fixture(robot="can_build_robots=yes robot_colonies=2.5 robot_colonies_with_free_buildings=0")
    assert receipt(actions.ROBOTS, target, fixture(), wrong)["verified"] is None
    assert actions.candidates(actions.ROBOTS, saved(fixture()), where=target)["candidates"][0]["parameters"] == target


def test_candidates_are_actor_scoped_filtered_bounded_and_versioned():
    result = actions.candidates(actions.RIGHTS, saved(fixture()), limit=1, where={"species_id": 1996488705})
    assert result["candidates"][0]["parameters"] == RIGHT_TARGET
    state = saved(fixture())
    state.same_version = False
    assert actions.candidates(actions.RIGHTS, state)["candidates"] == []
    with pytest.raises(ValueError):
        actions.candidates(actions.RIGHTS, saved(fixture()), where={"fleet_id": 1})
    with pytest.raises(ValueError):
        actions.candidates(actions.RIGHTS, saved(fixture()), lots=True)


def test_shared_pair_search_preserves_order_filters_and_scan_limits(monkeypatch):
    source = saved(fixture())
    first = RIGHT_TARGET
    second = {"species_id": 51, "template_species_id": 1996488705}
    result = actions.candidates(actions.RIGHTS, source)
    assert [row["parameters"] for row in result["candidates"]] == [first, second]
    assert result["scan_rows"] == 4 and result["truncated"] is False
    limited = actions.candidates(actions.RIGHTS, source, limit=1)
    assert [row["parameters"] for row in limited["candidates"]] == [first]
    assert limited["scan_rows"] == 3 and limited["truncated"] is True
    filtered = actions.candidates(actions.RIGHTS, source, where={"species_id": 51})
    assert [row["parameters"] for row in filtered["candidates"]] == [second]
    assert filtered["scan_rows"] == 4
    monkeypatch.setattr(actions, "SCAN_ROW_CAP", 2)
    capped = actions.candidates(actions.RIGHTS, source, limit=2)
    assert [row["parameters"] for row in capped["candidates"]] == [first]
    assert capped["scan_rows"] == 2 and capped["scan_truncated"] is True


def test_robot_settings_preserve_signed_engine_values():
    target = {"can_build_robots": True, "robot_colonies": "-1.25", "robot_colonies_with_free_buildings": "-0.00001"}
    rows = actions.bindings(actions.ROBOTS, target, 0, WorldStateIndex(fixture()))
    assert [r.value for r in rows[2:]] == [-125000, -1]
    after = fixture(robot="can_build_robots=yes robot_colonies=-1.25000 robot_colonies_with_free_buildings=-0.00001")
    assert receipt(actions.ROBOTS, target, fixture(), after)["verified"] is True
    target["robot_colonies"] = "-0.00000"
    assert actions.target_for(actions.ROBOTS, target)["robot_colonies"] == "0"


@pytest.mark.parametrize("value", ["92233720368547.75808", "-92233720368547.75809"])
def test_robot_fixed_values_cannot_overflow_native_i64(value):
    target = {"can_build_robots": True, "robot_colonies": value, "robot_colonies_with_free_buildings": "0"}
    with pytest.raises(ValidationError):
        actions.target_for(actions.ROBOTS, target)


@pytest.fixture(scope="module", params=("t373_before_1.sav", "t373_after_1.sav"))
def real_save(request):
    from iag.stellaris.execution.save_reconciliation import read_save
    root = next((p for p in Path(__file__).resolve().parents if (p / ".ogas-team/neon/T-357").is_dir()), None)
    override = os.environ.get("OGAS_SPECIES_REAL_SAVE")
    path = Path(override) if override else (root / ".ogas-team/theaters/actions/S-11/windows-evidence/t373b15/out" / request.param) if root else None
    if path is None or not path.is_file():
        pytest.skip("Set OGAS_SPECIES_REAL_SAVE to retained real4.6.2 t373b15 save")
    return read_save(path)


def test_retained_real462_rights_and_ai_values(real_save):
    current = actions.state(WorldStateIndex(real_save["gamestate"]), 0)
    assert current["owned"] == [1996488705]
    assert current["explicit_rights"][1996488705] == NORMAL
    assert current["default_rights"] == NORMAL
    assert current["robot_settings"]["robot_colonies"] == "0"
    assert current["robot_settings"]["robot_colonies_with_free_buildings"] == "0"
    assert actions.measure(actions.RIGHTS, RIGHT_TARGET, 0, WorldStateIndex(real_save["gamestate"]))["template_rights"] is None


def test_nested_explicit_species_rights_do_not_inherit_the_default():
    other = NORMAL | {"living_standard": "living_standard_good"}
    text = fixture(other=other, default=NORMAL)
    index = saved(text).snapshot.index
    current = actions.state(index, 0)
    assert current["default_rights"] == NORMAL
    assert current["explicit_rights"][51] == other
    assert actions.measure(actions.RIGHTS, RIGHT_TARGET, 0, index)["template_rights"] == other
