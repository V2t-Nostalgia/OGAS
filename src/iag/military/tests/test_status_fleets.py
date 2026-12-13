from iag.military import MilitaryService
from iag.military.tests.support import intent, plan_tree, synthetic_movement_port


def test_unobserved_status_fleets_is_null_and_accepts_port(tmp_path):
    service = MilitaryService(tmp_path)
    assert (
        service.status(
            "session-1", 0, movement_port=synthetic_movement_port(lambda _: None)
        )["fleets"]
        is None
    )


def test_status_summary_and_operation_have_complete_fleet_rows(tmp_path):
    service = MilitaryService(tmp_path)
    world = plan_tree()
    rows = service.status("session-1", 0, world=world)["fleets"]
    assert [row["fleet_id"] for row in rows] == [10, 11, 12]
    assert all(
        {"fleet_id", "ship_class", "can_move", "can_attack", "system_id"} <= row.keys()
        for row in rows
    )
    service.create("session-1", 0, intent(), world=world)
    result = service.status(
        "session-1",
        0,
        "op-1",
        world=world,
        movement_port=synthetic_movement_port(lambda _: None),
    )
    assert result["fleets"] == rows


def test_status_does_not_turn_unknown_callability_into_boolean(tmp_path):
    world = plan_tree()
    world["domains"]["military"]["fleets"][0]["callable_capabilities"] = {
        "move": None,
        "attack": None,
    }
    row = MilitaryService(tmp_path).status("session-1", 0, world=world)["fleets"][0]
    assert row["can_move"] is None
    assert row["can_attack"] is None
