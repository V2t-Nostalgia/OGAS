from types import SimpleNamespace as S
import pytest

from iag.stellaris.execution import colony_designation_actions as designation
from iag.stellaris.execution.product_actions import PRODUCT_ACTIONS, WINDOWS_461
from iag.stellaris.state.state_index import WorldStateIndex

TARGET = {"colony_id": 33, "designation": "col_generator"}


def world(owner=0, kind="col_city", final=None, changed="2208.02.30"):
    return '''country=
{
\t0=
\t{
\t\tcapital=10
\t}
}
planets=
{
\tplanet=
\t{
\t\t12=
\t\t{
\t\t\towner=%s
\t\t\tcolony=33
\t\t}
\t}
}
colony=
{
\t33=
\t{
\t\tcarrier={type=planet reference=12}
\t\tdesignation="%s"
\t\tfinal_designation="%s"
\t\tmanual_designation_changed_date=\t\t"%s"
\t}
}
''' % (owner, kind, final or kind, changed)


def saved(**changes):
    rules = S(index=S(effective_roots=lambda family: [
        ("test", S(key=key, all=lambda name: [])) for key in ("col_city", "col_generator", "col_mining")]))
    return S(same_version=True, snapshot=S(index=WorldStateIndex(world(**changes))), rules=rules,
             visible={"country_id": 0, "snapshot_id": "before", "game_date": "2215.01.01"})


def test_target_probes_require_exact_owned_colony_and_different_designation():
    result = designation._saved_probes(designation.ACTION, saved(), target=TARGET)
    assert [row["parameters"] for row in result["candidates"]] == [TARGET]
    assert result["authority"] == "saved_candidate_requires_current_native_validation"
    assert not designation._saved_probes(designation.ACTION, saved(owner=1), target=TARGET)["candidates"]
    assert not designation._saved_probes(designation.ACTION, saved(kind="col_generator"), target=TARGET)["candidates"]
    assert not designation._saved_probes(designation.ACTION, saved(), where={"colony_id": 99})["candidates"]
    with pytest.raises(ValueError, match="engine evaluation"):
        designation._saved_probes(designation.ACTION, saved(), resource_key="energy")


def test_public_query_only_enumerates_saved_probes_requiring_current_ui_witness():
    probes = designation.candidates(designation.ACTION, saved(), target=TARGET)
    assert [row["parameters"] for row in probes["candidates"]] == [TARGET]
    assert probes["authority"] == "saved_candidate_requires_current_native_validation"


@pytest.mark.parametrize("block_name,expected", [("potential",False),("possible",True),("allow",True),("valid",True)])
def test_saved_designation_filter_does_not_add_predicates_absent_from_the_ui(block_name,expected):
    source=saved()
    node=S(key="col_generator",all=lambda key: [S(scalar=lambda field:"no")] if key==block_name else [])
    source.rules.index.effective_roots=lambda family:[("test",node)]
    probes=designation.candidates(designation.ACTION,source,target=TARGET)
    assert bool(probes["candidates"]) is expected
    assert probes["authority"]=="saved_candidate_requires_current_native_validation"


def test_bindings_use_engine_definition_and_ownership_not_integer_definition_id():
    bindings = {row.field: row for row in designation.bindings(designation.ACTION, TARGET, 0, saved().snapshot.index)}
    assert (bindings["country"].reference_type, bindings["country"].value) == ("CCountry", 0)
    assert (bindings["colony"].reference_type, bindings["colony"].value) == ("CColony", 33)
    assert (bindings["designation"].storage_kind, bindings["designation"].text_value) == ("definition_pointer", "col_generator")
    with pytest.raises(ValueError, match="not an owned colony"):
        designation.bindings(designation.ACTION, TARGET, 1, saved().snapshot.index)


@pytest.mark.parametrize("changes,expected", [
    ({"kind": "col_generator", "changed": "2215.01.01"}, True),
    ({"kind": "col_generator"}, None),
    ({"kind": "col_generator", "final": "col_city", "changed": "2215.01.01"}, None),
    ({"owner": 1, "kind": "col_generator", "changed": "2215.01.01"}, None),
    ({}, None),
])
def test_effect_requires_attributable_date_designation_final_and_retained_owner(changes, expected):
    proof = designation.basis(designation.ACTION, TARGET, 0, saved())
    result = designation.read_effect(designation.ACTION, TARGET, 0,
        {"name": "after.sav", "sha256": "after", "date": "2215.02.01", "gamestate": world(**changes)},
        {"game_date": "2215.01.01", "department_effect_basis": proof})
    assert result["verified"] is expected


def test_new_action_is_pending_on_declared_builds_default_off_and_not_migrated():
    row = PRODUCT_ACTIONS[designation.ACTION]
    from iag.stellaris.execution.product_actions import WINDOWS_462
    assert row.builds == (WINDOWS_461, WINDOWS_462)
    assert not row.default_enabled and not row.managed_migrated and not row.presets
    assert row.desktop_qualification_for(WINDOWS_461) == "qualification_pending"
    assert row.quote_totals_pending_for(WINDOWS_461)
    assert row.desktop_qualification_for(WINDOWS_462) == "qualification_pending"
    assert row.quote_totals_pending_for(WINDOWS_462)


def test_same_colony_reference_on_another_carrier_does_not_confirm_designation():
    proof = designation.basis(designation.ACTION, TARGET, 0, saved())
    after = world(kind="col_generator", changed="2215.01.01").replace("12", "13")
    result = designation.read_effect(designation.ACTION, TARGET, 0,
        {"name": "counterexample.sav", "sha256": "synthetic", "date": "2215.01.01", "gamestate": after},
        {"game_date": "2215.01.01", "department_effect_basis": proof})
    assert result["verified"] is None


def test_automatic_saved_designation_is_not_fabricated_from_final_value():
    text = world(final="col_generator").replace('\t\tdesignation="col_city"\n', '')
    state = designation._state(WorldStateIndex(text), 0, 33)
    assert state["designation"] is None
    assert state["final_designation"] == "col_generator"
    proof = designation.basis(designation.ACTION, TARGET, 0, saved())
    result = designation.read_effect(designation.ACTION, TARGET, 0,
        {"name": "auto.sav", "sha256": "synthetic", "date": "2215.01.01", "gamestate": text},
        {"game_date": "2215.01.01", "department_effect_basis": proof})
    assert result["verified"] is None


def test_old_designation_basis_without_carrier_remains_unknown():
    proof = designation.basis(designation.ACTION, TARGET, 0, saved())
    proof["before"].pop("planet_id")
    result = designation.read_effect(designation.ACTION, TARGET, 0,
        {"name": "after.sav", "sha256": "synthetic", "date": "2215.01.01",
         "gamestate": world(kind="col_generator", changed="2215.01.01")},
        {"game_date": "2215.01.01", "department_effect_basis": proof})
    assert result["verified"] is None
