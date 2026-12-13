from types import SimpleNamespace as S

import pytest
from pydantic import ValidationError

from iag.stellaris.execution import terraforming_actions_t378 as t
from iag.stellaris.execution.terraforming_targets_t378 import (
    CancelTerraformingTarget, NativeTerraformLink, StartTerraformingTarget,
)
from iag.stellaris.state.state_index import WorldStateIndex

START = {"planet_id": 12, "terraform_link_index": 7, "target_class": "pc_ocean"}
CANCEL = {"planet_id": 12, "expected_target_class": "pc_ocean"}
LINKS = [{"index": 7, "from_class": "pc_continental", "to_class": "pc_ocean"},
         {"index": 9, "from_class": "pc_desert", "to_class": "pc_ocean"}]


def world(*, owner=0, process=None, planet_class="pc_continental", other=""):
    field = "" if process is None else "terraform_process={" + process + "}"
    return f'''country={{0={{}}}}
planets={{planet={{12={{owner={owner} planet_class="{planet_class}" {field}}} {other}}}}}
galactic_object={{0={{planet=12}}}}
'''


ACTIVE = 'progress=0 total=1800 planet_class="pc_ocean" who=0 initial_total_days=1800 total_days_effect_mult=1 paid={energy=2000}'


def saved(**kwargs):
    return S(same_version=True, snapshot=S(index=WorldStateIndex(world(**kwargs))),
             visible={"country_id": 0, "snapshot_id": "before", "game_date": "2400.01.01"})


def effect(action=t.START, target=None, before=None, after=None, date="2400.01.01", proof=None):
    target = target or (START if action == t.START else CANCEL)
    before = before or saved()
    posted = {"game_date": "2400.01.01", "department_effect_basis":
              t.basis(action, target, 0, before) if proof is None else proof}
    return t.read_effect(action, target, 0, {"name": "after.sav", "sha256": "after",
        "date": date, "gamestate": after or world(process=ACTIVE)}, posted)


@pytest.mark.parametrize("model,data", [
    (StartTerraformingTarget, {**START, "planet_id": -1}),
    (StartTerraformingTarget, {**START, "planet_id": 0xFFFFFFFF}),
    (StartTerraformingTarget, {**START, "terraform_link_index": True}),
    (StartTerraformingTarget, {**START, "terraform_link_index": -1}),
    (StartTerraformingTarget, {**START, "terraform_link_index": 0x80000000}),
    (StartTerraformingTarget, {**START, "country_id": 1}),
    (StartTerraformingTarget, {**START, "target_class": "pc_ocean }"}),
    (CancelTerraformingTarget, {**CANCEL, "expected_target_class": ""}),
])
def test_strict_targets(model, data):
    with pytest.raises(ValidationError):
        model.model_validate(data)


def test_candidates_use_current_link_indices_and_leave_tech_to_native():
    source = saved()
    # No saved technology approximation: this is explicitly a validation probe.
    result = t.candidates(t.START, source, native_links=LINKS)
    assert [r["parameters"] for r in result["candidates"]] == [START]
    assert result["authority"] == "saved_candidate_requires_current_native_validation"
    assert result["candidates"][0]["evidence"]["eligibility"] == "requires_current_native_validation"
    assert not t.candidates(t.START, source)["candidates"]
    assert not t.candidates(t.START, source, native_links=LINKS, where={"planet_id": 13})["candidates"]
    assert not t.candidates(t.START, source, native_links=LINKS, definition_key="pc_desert")["candidates"]
    assert not t.candidates(t.START, source, native_links=LINKS, target={**START, "terraform_link_index": 8})["candidates"]


def test_candidate_ownership_and_active_process():
    assert not t.candidates(t.START, saved(owner=1), native_links=LINKS)["candidates"]
    assert not t.candidates(t.START, saved(process=ACTIVE), native_links=LINKS)["candidates"]
    assert [r["parameters"] for r in t.candidates(t.CANCEL, saved(process=ACTIVE))["candidates"]] == [CANCEL]
    assert not t.candidates(t.CANCEL, saved())["candidates"]
    assert not t.candidates(t.CANCEL, saved(process=ACTIVE.replace("who=0", "who=1")))["candidates"]


def test_uncolonized_planet_requires_owned_system_and_foreign_colony_is_excluded():
    source = saved(owner=4294967295)
    source.snapshot.index.starbase_identities = lambda: {1: {"owner_country_id": 0, "system_id": 0}}
    assert t.candidates(t.START, source, native_links=LINKS)["candidates"][0]["parameters"] == START
    source.snapshot.index.starbase_identities = lambda: {1: {"owner_country_id": 1, "system_id": 0}}
    assert not t.candidates(t.START, source, native_links=LINKS)["candidates"]
    assert not t._state(WorldStateIndex(world(owner=1)), 0, 12, {12: 0})


def test_filter_errors_and_rules_mismatch_are_explicit():
    with pytest.raises(ValueError, match="Unknown semantic"):
        t.candidates(t.START, saved(), native_links=LINKS, where={"who": 1})
    with pytest.raises(ValueError, match="engine evaluation"):
        t.candidates(t.START, saved(), resource_key="energy")
    with pytest.raises(ValueError, match="unique"):
        t.candidates(t.START, saved(), native_links=LINKS*2)
    source = saved()
    source.same_version = False
    assert t.candidates(t.START, source, native_links=LINKS)["status"] == "rules_version_mismatch"


def test_bounded_candidates_and_exact_filter():
    source = saved()
    links = [{**LINKS[0], "index": i, "to_class": f"pc_test{i}"} for i in range(70)]
    result = t.candidates(t.START, source, native_links=links, limit=2)
    assert len(result["candidates"]) == 2
    assert result["scan_rows"] == 64 and result["scan_truncated"]
    result = t.candidates(t.START, source, native_links=links, where={"terraform_link_index": 69})
    assert result["candidates"][0]["parameters"]["terraform_link_index"] == 69


def test_bindings_are_exact_and_actor_is_never_caller_supplied():
    rows = {r.field: r for r in t.bindings(t.START, START, 0, saved().snapshot.index,
                                       catalog=S(terraform_links=LINKS))}
    assert set(rows) == {"planet", "terraform_link", "who"}
    assert (rows["who"].value, rows["who"].reference_type) == (0, "CCountry")
    assert (rows["planet"].value, rows["planet"].reference_type) == (12, "CPlanet")
    assert (rows["terraform_link"].storage_kind, rows["terraform_link"].value) == ("i32", 7)
    assert NativeTerraformLink.model_validate(LINKS[0]).index == 7
    cancelled = t.bindings(t.CANCEL, CANCEL, 0, saved(process=ACTIVE).snapshot.index)
    assert {r.field for r in cancelled} == {"planet", "who"}


@pytest.mark.parametrize("links", [[], [{**LINKS[0], "to_class": "pc_desert"}],
                                   [{**LINKS[0], "from_class": "pc_desert"}]])
def test_stale_or_mismatched_native_link_is_not_bound(links):
    with pytest.raises(ValueError, match="current Native link"):
        t.bindings(t.START, START, 0, saved().snapshot.index, catalog=S(terraform_links=links))


def test_start_effect_uses_same_frame_target_and_progress_only():
    result = effect()
    assert result["verified"] is True
    assert result["observed"]["after"]["process"]["progress"] == "0"
    assert result["reason"] == "terraform_process_started"
    # Unquoted resource/research/world changes have no effect on this declaration.
    assert effect(after=world(process=ACTIVE) + '\nunrelated={energy=3 research=999}')['verified'] is True


@pytest.mark.parametrize("process", [None, ACTIVE.replace('pc_ocean', 'pc_desert'),
    ACTIVE.replace('who=0', 'who=1'), ACTIVE.replace('progress=0', 'progress=nan'),
    ACTIVE.replace('total=1800 ', ''), ACTIVE.replace('progress=0', 'progress=-1')])
def test_start_wrong_or_missing_declared_effect_remains_unknown(process):
    assert effect(after=world(process=process))["verified"] is None


def test_no_retroactive_or_preexisting_proof():
    assert effect(date="2399.12.30")["verified"] is None
    assert effect(proof={})["verified"] is None
    assert effect(before=saved(process=ACTIVE))["verified"] is None
    assert effect(after=world(owner=1, process=ACTIVE))["verified"] is None


def test_cancel_only_confirms_removal_of_exact_process_not_completion_or_refund():
    source = saved(process=ACTIVE)
    result = effect(t.CANCEL, before=source, after=world())
    assert result["verified"] is True and result["reason"] == "terraform_process_cancelled"
    assert "refund" not in result["observed"]
    assert effect(t.CANCEL, before=source, after=world(process=ACTIVE))["verified"] is None
    assert effect(t.CANCEL, before=source, after=world(planet_class="pc_ocean"))["verified"] is None
    assert effect(t.CANCEL, before=saved(), after=world())["verified"] is None


def test_unknown_process_shape_cannot_confirm_cancel():
    bad = world().replace('planet_class="pc_continental"', 'planet_class="pc_continental" terraform_process=unknown')
    assert effect(t.CANCEL, before=saved(process=ACTIVE), after=bad)["verified"] is None


@pytest.mark.parametrize("model,action,target", [
    (StartTerraformingTarget,t.START,START), (CancelTerraformingTarget,t.CANCEL,CANCEL),
])
def test_parent_registry_wrapper_integrates_without_a_circular_import(model,action,target):
    from iag.stellaris.execution.action_registry import SemanticTarget, _pending_native
    wrapper = type(model.__name__, (model, SemanticTarget), {})
    spec = _pending_native(action, wrapper)
    assert spec.validate_target(target).model_dump(mode="json") == target
    assert not spec.broker_enabled_backends
