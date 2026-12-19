"""Prepared focused checks. T-378.43 W6 does not execute this test module."""
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from iag.rules.saved_expansion import SavedExpansionCandidates
from iag.stellaris.execution import player_parameter_branches_t378 as branch
from iag.stellaris.execution.department_actions import windows_expansion_bindings, department_parameters
from iag.stellaris.execution.native_runtime import NativeRuntimeTool
from iag.stellaris.execution.product_actions import PRODUCT_ACTIONS

TASK = Path(os.environ.get("OGAS_T378_BRANCH_ARTIFACTS",
    Path(__file__).resolve().parents[5] / ".ogas-team/theaters/actions/S-12/W6-player-parameter-branches"))


class ActualIndex:
    def __init__(self, data):
        self.tables = {name: {int(k): v for k, v in rows.items()} for name, rows in data["tables"].items()}
        self.planet_rows = {int(k): v for k, v in data["planets"].items()}

    def numeric_map(self, name):
        return self.tables[name]

    def optional_numeric_map(self, name):
        return self.tables.get(name, {})

    def planets(self):
        return self.planet_rows


@pytest.fixture
def saved():
    data = json.loads(Path(os.environ.get("OGAS_T378_BRANCH_FIXTURE", TASK / "ACTUAL_FIXTURE.json")).read_text())
    index = ActualIndex(data)
    result = SimpleNamespace(actor=data["actor"], same_version=True,
                             snapshot=SimpleNamespace(index=index),
                             visible={"snapshot_id": data["source_sha256"]},
                             fleets=data["domains"]["military"]["fleets"])
    result.expansion_orders = SavedExpansionCandidates(index, result.actor, data["domains"],
                                                       lambda: data["deposit_productions"])
    return result


@pytest.fixture
def catalog():
    profile = json.loads((TASK / "PROFILE.json").read_text())
    return SimpleNamespace(station_classes={"shipclass_mining_station": 5,
        "shipclass_research_station": 6, "shipclass_observation_station": profile["observation_class"]})


@pytest.mark.parametrize("action", ("survey_system", "build_mining_station", "build_research_station"))
def test_omitted_planet_preserves_original_target_bindings_and_identity_tool(action, saved, catalog):
    target = {"fleet_id": 2, "system_id": 217}
    assert branch.target_data(action, target) == target
    assert branch.bindings(action, target, 0, saved.snapshot.index, catalog) == windows_expansion_bindings(
        action, target, catalog.station_classes)
    entry = PRODUCT_ACTIONS[action]
    old = NativeRuntimeTool(action_type=action, action_version=1, application_id=entry.application,
        description=entry.description_en, risk_class=entry.risk_class,
        verification_state="native_valid", parameters=department_parameters(action),
        candidate_validation_required=True, verification_scope="windows_department_exact")
    # Parent's patched registry exposes optional parameters; freeze only the
    # original first two fields when comparing the legacy omitted-target tool.
    original = old.model_copy(update={"parameters": tuple(p for p in old.parameters
                                                          if p.name in ("fleet_id", "system_id"))})
    expanded = old.model_copy(update={"parameters": branch.parameters(action)})
    assert branch.identity_tool(action, target, expanded) == original.model_dump(mode="json")


def test_actual_t375_other_fleet_reservation_is_excluded(saved):
    assert 2400 in branch.active_station_order_targets(saved.snapshot.index, 0)
    assert branch.point_evidence("build_research_station", saved,
        {"fleet_id": 2, "system_id": 217, "planet_id": 2400}) is None
    # Fleet 660 has a queued order for 2405, distinct from its active order.
    index = saved.snapshot.index
    assert 2405 in branch.active_station_order_targets(index, 0)
    assert branch.point_evidence("build_research_station", saved,
        {"fleet_id": 2, "system_id": 217, "planet_id": 2405}) is None


def test_exact_point_is_available_after_queued_reservation_clears(saved):
    index = saved.snapshot.index
    fleet = index.numeric_map("fleet")
    old = fleet[660]
    from iag.stellaris.state.fleet_profiles import optional_section
    order = optional_section(old, "order")
    assert "2405" in order
    fleet[660] = old.replace(order, "")
    assert 2405 not in branch.active_station_order_targets(index, 0)
    point = branch.point_evidence("build_research_station", saved,
        {"fleet_id": 2, "system_id": 217, "planet_id": 2405})
    assert point["target_deposit_count"] == 1
    assert [r["planet_id"] for r in point["eligible_planets"]] == [2405]
    assert point["total_cost"] is None


def test_legacy_candidate_reader_receives_its_original_signature(saved):
    seen = {}
    def original(action, *, limit, target, lots, definition_key):
        seen.update(action=action, limit=limit, target=target, lots=lots, definition_key=definition_key)
        return {"candidates": [{"parameters": target}], "truncated": False}
    saved.query = original
    target = {"fleet_id": 2, "system_id": 217}
    result = branch.candidates("build_research_station", saved, target=target)
    assert result["candidates"][0]["parameters"] == target
    assert seen["action"] == "build_research_station"


@pytest.mark.parametrize("action", ("build_mining_station", "build_research_station"))
def test_system_wide_request_fits_the_legacy_reader_at_the_native_query_budget(action, saved):
    from iag.applications.native_discovery import VALIDATION_BUDGET
    from iag.rules.saved_department_actions import LIMIT
    seen = []
    saved.query = lambda action, *, limit, **kwargs: seen.append(limit) or {"candidates": []}
    # windows_department.query asks semantic sources for the whole validation budget;
    # the legacy reader refuses anything above its own cap.
    branch.candidates(action, saved, limit=VALIDATION_BUDGET, target={"fleet_id": 2, "system_id": 217})
    assert VALIDATION_BUDGET > LIMIT and seen == [LIMIT]


@pytest.mark.parametrize("queue,expected", (("replace", (0, 0)), ("first", (1, 1)), ("last", (1, 0))))
def test_exact_holder_replaces_system_binding_and_retains_queue_flags(queue, expected, saved, catalog):
    target = {"fleet_id": 2, "system_id": 217, "planet_id": 2405, "queue": queue}
    bindings = {b.field: b for b in branch.bindings("build_research_station", target, 0,
                                                  saved.snapshot.index, catalog)}
    assert "galactic_object" not in bindings
    assert bindings["deposit_holder"].reference_type == "CPlanet"
    assert bindings["deposit_holder"].value == 2405
    assert (bindings["queue"].value, bindings["queue_to_front"].value) == expected
    assert bindings["class"].value == catalog.station_classes["shipclass_research_station"]


def test_exact_holder_must_belong_to_the_selected_saved_system(saved, catalog):
    with pytest.raises(ValueError, match="relationship_missing"):
        branch.bindings("build_research_station",
            {"fleet_id": 2, "system_id": 130, "planet_id": 2405}, 0, saved.snapshot.index, catalog)


def test_actual_order_for_2400_does_not_count_as_2405_effect(saved):
    left = branch.measure("build_research_station",
        {"fleet_id": 660, "system_id": 217, "planet_id": 2400}, 0, saved.snapshot.index)
    right = branch.measure("build_research_station",
        {"fleet_id": 660, "system_id": 217, "planet_id": 2405}, 0, saved.snapshot.index)
    assert any(r["order_id"] == 8 for r in left["orders"])
    # The actual fleet already has a second order9 for2405. Only order8
    # belongs to2400; an existing order for2405 is part of its own baseline.
    assert all(r["planet_id"] == 2405 and r["order_id"] != 8 for r in right["orders"])
    assert {r["order_id"] for r in left["orders"]}.isdisjoint(
        r["order_id"] for r in right["orders"])


def test_observation_uses_actual_primitive_planet_and_sdk_class(saved, catalog):
    target = {"fleet_id": 2, "system_id": 217, "planet_id": 2398}
    point = branch.point_evidence("build_observation_station", saved, target)
    assert point["eligible_planets"][0]["primitive_country_id"] is not None
    bindings = {b.field: b for b in branch.bindings("build_observation_station", target, 0,
                                                  saved.snapshot.index, catalog)}
    assert bindings["class"].value == catalog.station_classes["shipclass_observation_station"]
    assert bindings["deposit_holder"].value == 2398
    with pytest.raises(ValueError):
        branch.target_data("build_observation_station", {"fleet_id": 2, "system_id": 217})


def test_price_requires_current_exact_command_total():
    unknown = branch.quote_data(SimpleNamespace(native_cost_check=None, native_cost={"minerals": 10000000}))
    assert unknown["price"] is None and unknown["price_status"] == "unknown"
    quote = branch.quote_data(SimpleNamespace(native_cost_check={"minerals": 10000000}))
    assert quote["price"] == {"minerals": 100}
    assert quote["price_target_count"] == 1


def test_exact_survey_queue_on_actual_saved_target(saved, catalog):
    data = json.loads((TASK / "ACTUAL_FIXTURE.json").read_text(encoding="utf-8"))
    target = data["example_proposals"]["survey_system"][0]["parameters"]
    rows = branch.candidates("survey_system", saved, target=target)
    assert rows["candidates"][0]["parameters"] == target
    fields = {b.field: b for b in branch.bindings("survey_system", target, 0,
                                                saved.snapshot.index, catalog)}
    assert "class" not in fields and "galactic_object" not in fields
    assert fields["deposit_holder"].value == target["planet_id"]
    assert (fields["queue"].value, fields["queue_to_front"].value) == (1, 0)


def test_two_trailing_optional_parameters_are_valid_after_parent_integration():
    values = dict(action_type="build_research_station", action_version=1,
        application_id="economy_governance", description="Build research station",
        risk_class="state_change", verification_state="build_validation_pending")
    params = branch.parameters("build_research_station")
    assert len(NativeRuntimeTool(parameters=params, **values).parameters) == 4
    with pytest.raises(ValueError, match="Optional runtime parameters must follow required"):
        NativeRuntimeTool(parameters=(params[0], params[2], params[1]), **values)
