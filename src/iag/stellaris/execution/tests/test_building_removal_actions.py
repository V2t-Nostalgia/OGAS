from types import SimpleNamespace as S
import json
import pytest

from iag.stellaris.execution import building_removal_actions as removal
from iag.stellaris.state.state_index import WorldStateIndex


def world(*, owner=9, linked=True, exists=True, killed=False):
    def collection(name, records):
        return name + "=\n{\n" + "".join(
            "\t" + str(key) + "=\n\t{\n" + "\n".join("\t\t" + line for line in raw.splitlines()) +
            "\n\t}\n" for key, raw in records.items()) + "}\n"
    return (collection("country", {9: 'name="Managed"\nmodules={ standard_economy_module={ resources={ energy=12.34567 minerals=7 } } }', 0: 'name="Player"'}) +
            "planets=\n{\n" + collection("planet", {100: f"owner={owner}\ncolony=10\nbuild_queue=30"}) + "}\n" +
            collection("colony", {10: "carrier={type=planet reference=100}\ndistricts=\n{\n20\n}"}) +
            collection("districts", {20: 'type="district_city"\nlevel=1\nzones=\n{\n21\n}'}) +
            collection("zones", {21: 'type="zone_city"\nbuildings=\n{\n' + ('31' if linked else '') + '\n}'}) +
            collection("buildings", {31: 'type="building_research_lab_1"\nposition=0' +
                                      ("\nkilled=yes" if killed else "")} if exists else {}))


TARGET = {"colony_id": 10, "building_object_id": 31}


def saved(index):
    return S(same_version=True, snapshot=S(index=index),
             visible={"country_id": 9, "snapshot_id": "before", "game_date": "2255.01.01"})


def test_exact_owned_candidate_and_native_bindings():
    index = WorldStateIndex(world())
    candidates = removal.candidates("demolish_building", saved(index))
    assert [row["parameters"] for row in candidates["candidates"]] == [TARGET]
    native = removal.bindings("demolish_building", TARGET, 9, index)
    bindings = {row.field: row.value for row in native}
    assert bindings == {"colony": 10, "building": 31, "building_owner": 9}
    # External wire contract: generated460 SDK kFields43/CDestroyBuildingCommand.
    # A scalar with the same number is rejected before construction by Native.
    assert {row.field: (row.storage_kind, row.reference_type) for row in native} == {
        "colony": ("ref", "CColony"), "building": ("ref", "CBuilding"),
        "building_owner": ("ref", "CCountry")}
    assert not removal.candidates("demolish_building", saved(WorldStateIndex(world(owner=0))))["candidates"]
    with pytest.raises(ValueError, match="exact actor colony"):
        removal.bindings("demolish_building", TARGET, 0, index)


@pytest.mark.parametrize("changes,expected", [
    ({}, None), ({"linked": False}, None),
    ({"linked": False, "exists": False}, True),
    ({"linked": False, "killed": True}, True),
    ({"linked": False, "exists": False, "owner": 0}, None),
])
def test_receipt_requires_object_removal_and_retained_actor_ownership(changes, expected):
    before = saved(WorldStateIndex(world()))
    basis = removal.basis("demolish_building", TARGET, 9, before)
    assert json.loads(json.dumps(basis))["resources_before"]["energy"] == "12.34567"
    evidence = removal.read_effect("demolish_building", TARGET, 9,
        {"name": "autosave.sav", "sha256": "after", "date": "2255.02.01", "gamestate": world(**changes)},
        {"game_date": "2255.01.01", "department_effect_basis": basis})
    assert evidence["verified"] is expected
    assert json.loads(json.dumps(evidence))["observed"]["resources_after"]["energy"] == "12.34567"


@pytest.mark.parametrize("mutation", ["carrier", "district", "zone", "zone_slot"])
def test_removal_does_not_confirm_destruction_of_the_original_location(mutation):
    before = saved(WorldStateIndex(world()))
    after = world(linked=False, exists=False)
    if mutation == "carrier":
        after = after.replace("100", "101")
    elif mutation == "district":
        after = after.replace("\t\t20\n", "\t\t22\n").replace("\t20=", "\t22=")
    elif mutation == "zone":
        after = after.replace("\t\t21\n", "\t\t23\n").replace("\t21=", "\t23=")
    else:
        after = after.replace("\t\t21\n", "\t\t4294967295\n\t\t21\n")
    evidence = removal.read_effect("demolish_building", TARGET, 9,
        {"name": "counterexample.sav", "sha256": "synthetic", "date": "2255.01.01", "gamestate": after},
        {"game_date": "2255.01.01", "department_effect_basis": removal.basis("demolish_building", TARGET, 9, before)})
    assert evidence["verified"] is None


def test_zero_object_country_colony_and_position_are_valid_and_removal_is_exact():
    target = {"colony_id": 0, "building_object_id": 0}
    text = world().replace("owner=9", "owner=0").replace("colony=10", "colony=0")
    text = text.replace("\t10=", "\t0=").replace("\t\t31\n", "\t\t0\n").replace("\t31=", "\t0=")
    source = saved(WorldStateIndex(text))
    source.visible["country_id"] = 0
    assert removal.candidates("demolish_building", source)["candidates"][0]["parameters"] == target
    assert removal.bindings("demolish_building", target, 0, source.snapshot.index)[-1].value == 0
    proof = removal.basis("demolish_building", target, 0, source)
    assert proof["before"]["position"] == 0
    assert proof["before"]["object_id"] == 0
    after = text.replace("\t\t0\n", "").replace('\t0=\n\t{\n\t\ttype="building_research_lab_1"\n\t\tposition=0\n\t}\n','')
    result = removal.read_effect("demolish_building", target, 0,
        {"name": "zero.sav", "sha256": "synthetic", "date": "2255.01.01", "gamestate": after},
        {"game_date": "2255.01.01", "department_effect_basis": proof})
    assert result["verified"] is True


def test_moved_live_object_and_old_basis_without_location_are_unknown():
    before = saved(WorldStateIndex(world()))
    proof = removal.basis("demolish_building", TARGET, 9, before)
    moved = world().replace('position=0', 'position=1')
    for after, basis in [(moved, proof), (world(linked=False), proof),
        (world(linked=False, exists=False), {**proof, "before": {"object_id": 31,
                                        "type": "building_research_lab_1", "position": 0}})]:
        result = removal.read_effect("demolish_building", TARGET, 9,
            {"name": "negative.sav", "sha256": "synthetic", "date": "2255.02.01", "gamestate": after},
            {"game_date": "2255.01.01", "department_effect_basis": basis})
        assert result["verified"] is None
