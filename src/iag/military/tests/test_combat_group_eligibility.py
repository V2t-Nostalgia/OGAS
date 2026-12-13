from __future__ import annotations

import json
import tempfile
from dataclasses import replace
from pathlib import Path

import pytest

from iag.military import DurableMilitaryStore, MilitaryService
from iag.military.errors import MilitaryError
from iag.military.model import (
    ArmyGroupSpec,
    FleetState,
    MilitaryWorldView,
    OperationPlan,
    StrategicIntent,
)
from iag.military.planner import OperationPlanner
from iag.military.tests.support import fleet as observed_combat
from iag.military.tests.test_service import FakeExecutor, authority
from iag.stellaris.state.fleet_profiles import (
    direct_bare_scalar,
    fleet_availability,
    integer_values,
    military_fleet_callability,
    movement_profile,
    optional_section,
)

FIXTURE = json.loads(
    (Path(__file__).parent / "fixtures/combat_groups_461.json").read_text(
        encoding="utf-8"
    )
)
PROFILES = {e["fleet_id"]: e["profile"] for e in FIXTURE["examples"]}


def world_for(*rows, manual=()):
    return MilitaryWorldView.from_observation(
        {
            "session_id": "archive-461",
            "country_id": 0,
            "snapshot_id": FIXTURE["source_sha256"],
            "source": "save",
            "manual_fleet_ids": manual,
            "domains": {
                "military": {
                    "owner_country_id": 0,
                    "systems": FIXTURE["systems"],
                    "fleets": list(rows),
                }
            },
        }
    )


def intent_for(**changes):
    return StrategicIntent.from_mapping(
        {
            "operation_id": "combat",
            "name": "Archived fleet planning",
            "start_system_id": FIXTURE["start_system_id"],
            "endpoint_system_id": FIXTURE["endpoint_system_id"],
            **changes,
        }
    )


def group_for(flagship, members=()):
    return ArmyGroupSpec.from_mapping(
        {
            "group_id": "combat",
            "role": "ASSAULT",
            "flagship_fleet_id": flagship,
            "member_fleet_ids": list(members),
            "anchor_system_id": FIXTURE["start_system_id"],
        }
    )


def test_actual_save_auto_group_excludes_starbase_civilians_and_facilities():
    plan = OperationPlanner().plan(intent_for(), world_for(*PROFILES.values()))
    assert plan.groups[0].flagship_fleet_id == 3
    assert plan.groups[0].member_fleet_ids == ()


def test_actual_missing_movement_proof_survives_projection_and_round_trip():
    fleet = FleetState.from_profile(PROFILES[3])
    assert fleet.can_move is None
    assert fleet.can_attack is None
    assert FleetState.from_dict(fleet.to_dict()).can_move is None


@pytest.mark.parametrize("fleet_id", [0, 1, 2, 307, 311, 472])
def test_explicit_groups_cannot_bypass_combat_category(fleet_id):
    world = world_for(*PROFILES.values())
    with pytest.raises(MilitaryError):
        OperationPlanner().plan(
            intent_for(groups=[group_for(fleet_id).to_dict()]), world
        )


@pytest.mark.parametrize("example", FIXTURE["examples"], ids=lambda e: e["case"])
def test_fixture_projections_match_original_saved_fields(example):
    block, row = example["original_fleet_block"], example["profile"]
    assert FIXTURE["version"] == 'version="Corona Borealis v4.6.1"'
    assert (
        FIXTURE["source_sha256"]
        == "3a2e6bcdae102f57b24c3522a1dadb276c36f98e3ef2cc384676ec7e90e2e960"
    )
    assert direct_bare_scalar(block, "ship_class") == row["ship_class"]
    # Missing proof is original save evidence, not an injected military default.
    assert optional_section(block, "settings") == ""
    assert row["mobile"] is row["valid_for_combat"] is None
    assert movement_profile(block) == row["movement"]
    availability, reasons = fleet_availability(
        ship_class=row["ship_class"],
        ship_ids=integer_values(block, "ships"),
        mobile=None,
        valid_for_combat=None,
        movement=movement_profile(block),
        mia_origin=row["mia_from_system_id"],
        combat_fleet_ids=row["in_combat_with"],
    )
    assert (availability, reasons) == (row["availability"], row["availability_reasons"])
    callability = military_fleet_callability(
        availability=availability,
        movement=row["movement"],
        has_current_order=row["has_current_order"],
    )
    assert callability["move_callable_now"] is row["callable_capabilities"]["move"]


def test_unknown_combat_can_be_planned_offline_with_visible_reasons():
    world = world_for(PROFILES[3])
    planner = OperationPlanner()
    for groups in ([], [group_for(3).to_dict()]):
        plan = planner.plan(intent_for(groups=groups), world)
        diagnostic = plan.to_dict()["fleet_eligibility"]["3"]
        assert diagnostic["status"] == "UNKNOWN"
        assert diagnostic["planning_allowed"] is True
        assert "mobile_not_recorded_in_save" in diagnostic["reasons"]
        assert "move_callability_unknown" in diagnostic["reasons"]
        assert OperationPlan.from_dict(plan.to_dict()).to_dict() == plan.to_dict()
    restored = MilitaryWorldView.from_dict(world.to_dict())
    assert restored.fleet(3).to_dict() == world.fleet(3).to_dict()
    assert restored.fleet(3).can_move is None
    assert restored.fleet(3).available is False


@pytest.mark.parametrize("fleet_id", [0, 1, 2, 307, 311, 472])
def test_explicit_member_and_requested_flagship_use_same_category_rule(fleet_id):
    world = world_for(*PROFILES.values())
    planner = OperationPlanner()
    with pytest.raises(MilitaryError, match="not_a_combat_fleet"):
        planner.plan(intent_for(groups=[group_for(3, [fleet_id]).to_dict()]), world)
    with pytest.raises(MilitaryError, match="not_a_combat_fleet"):
        planner.plan(intent_for(flagship_fleet_id=fleet_id), world)
    plan = planner.plan(intent_for(), world)
    with pytest.raises(MilitaryError, match="not_a_combat_fleet"):
        planner.edit(
            plan,
            world,
            group_updates=[
                {
                    "group_id": "assault",
                    "member_fleet_ids": [fleet_id],
                }
            ],
        )


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"can_move": False}, "move_not_callable"),
        ({"mobile": False}, "fleet_is_not_mobile"),
        ({"valid_for_combat": False}, "valid_for_combat_is_false"),
        ({"stationary_installation": True}, "stationary_installation"),
        ({"manual": True}, "manual_control"),
        ({"alive": False}, "fleet_not_alive"),
        ({"system_id": None}, "fleet_location_unobserved"),
    ],
)
def test_auto_and_explicit_groups_share_observed_disqualifications(changes, reason):
    world = world_for(observed_combat(3, FIXTURE["start_system_id"]))
    rejected = replace(world.fleet(3), **changes)
    world = replace(world, fleets={3: rejected})
    for groups in ([], [group_for(3).to_dict()]):
        with pytest.raises(MilitaryError, match=reason):
            OperationPlanner().plan(intent_for(groups=groups), world)


def test_manual_evidence_blocks_auto_and_explicit_membership():
    world = world_for(PROFILES[3], manual=[3])
    with pytest.raises(MilitaryError, match="manual_control"):
        OperationPlanner().plan(intent_for(), world)
    with pytest.raises(MilitaryError, match="manual_control"):
        OperationPlanner()._validate_groups((group_for(3),), world)


def test_category_is_required_even_with_positive_power_and_move_callability():
    row = observed_combat(3, FIXTURE["start_system_id"], power=10000)
    del row["ship_class"]
    world = world_for(row)
    assert world.fleet(3).can_move is True
    diagnostic = world.fleet(3).combat_group_eligibility.to_dict()
    assert diagnostic == {
        "status": "UNKNOWN",
        "planning_allowed": False,
        "reasons": ["ship_class_not_observed"],
    }
    with pytest.raises(MilitaryError, match="ship_class_not_observed"):
        OperationPlanner().plan(intent_for(), world)


def test_availability_label_does_not_invent_move_callability():
    row = {**PROFILES[3], "availability": "AVAILABLE"}
    row.pop("callable_capabilities")
    row.pop("move_callable_now")
    state = FleetState.from_profile(row)
    assert state.can_move is None
    assert state.available is False
    assert state.combat_group_eligibility.status == "UNKNOWN"


@pytest.mark.parametrize("fleet_id", [0, 1, 2, 307, 311, 472])
def test_noncombat_category_cannot_be_overridden_by_positive_callability(fleet_id):
    # Explicit observation perturbation of real noncombat rows; not save evidence.
    row = {
        **PROFILES[fleet_id],
        "availability": "AVAILABLE",
        "callable_capabilities": {"move": True, "attack": True},
    }
    world = world_for(row)
    assert world.fleet(fleet_id).can_move is True
    with pytest.raises(MilitaryError, match="not_a_combat_fleet"):
        OperationPlanner().plan(intent_for(), world)


def test_confirmed_callable_fleet_precedes_higher_power_unknown_flagship():
    known = observed_combat(9, FIXTURE["start_system_id"], power=0)
    plan = OperationPlanner().plan(intent_for(), world_for(PROFILES[3], known))
    assert plan.groups[0].flagship_fleet_id == 9
    assert plan.groups[0].member_fleet_ids == (3,)
    assert plan.fleet_eligibility[9]["status"] == "ELIGIBLE"
    assert plan.fleet_eligibility[3]["status"] == "UNKNOWN"


def test_redirectable_in_transit_combat_fleet_is_still_plannable():
    row = observed_combat(
        3,
        FIXTURE["start_system_id"],
        in_transit=True,
        target_system_id=FIXTURE["endpoint_system_id"],
    )
    world = world_for(row)
    assert world.fleet(3).in_transit is True
    assert world.fleet(3).available is False
    plan = OperationPlanner().plan(intent_for(), world)
    assert plan.groups[0].flagship_fleet_id == 3
    assert plan.fleet_eligibility[3]["status"] == "ELIGIBLE"


def test_edit_refreshes_unknown_diagnostic_after_observed_callability():
    planner = OperationPlanner()
    plan = planner.plan(intent_for(), world_for(PROFILES[3]))
    world = world_for(observed_combat(3, FIXTURE["start_system_id"]))
    edited = planner.edit(plan, world)
    assert edited.fleet_eligibility[3] == {
        "status": "ELIGIBLE",
        "planning_allowed": True,
        "reasons": [],
    }


@pytest.mark.parametrize("emergency", [False, True])
def test_unknown_movement_is_planning_only_even_with_executor_and_authority(emergency):
    executor = FakeExecutor()
    with tempfile.TemporaryDirectory() as directory:
        service = MilitaryService(
            DurableMilitaryStore(Path(directory)),
            executor=executor,
            authority=authority(),
        )
        world = world_for(PROFILES[3])
        created = service.create(
            "archive-461",
            0,
            intent_for(
                emergency=emergency,
                allow_flagship_emergency=emergency,
            ),
            world,
        )
        assert created["plan"]["fleet_eligibility"]["3"]["status"] == "UNKNOWN"
        service.tick("archive-461", 0, world=world)
        assert executor.calls == []
