from __future__ import annotations

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from iag.military import (
    CampaignDirection,
    ControlState,
    DurableMilitaryStore,
    FleetControl,
    MilitaryError,
    MilitaryService,
    native_ai_may_execute,
)
from iag.military.tests.support import (
    fleet,
    intent,
    observation,
    plan_tree,
    synthetic_movement_port,
    system,
)
from iag.platform.session_policy import SessionWriteDenied
from iag.stellaris.execution.action_registry import ActionRisk
from iag.stellaris.execution.broker import ExecutionAuthority


def authority(country_id: int = 0) -> ExecutionAuthority:
    return ExecutionAuthority(
        application_id="fleet_operations",
        execution_authorized=True,
        granted_action_types=("move_fleet", "attack_fleet"),
        allowed_risk_classes=(
            ActionRisk.STATE_CHANGE,
            ActionRisk.DESTRUCTIVE_STATE_CHANGE,
        ),
        actor_country_id=country_id,
    )


class FakeExecutor:
    def __init__(self, status: str = "confirmed_by_packet") -> None:
        self.status = status
        self.calls = []
        self.raise_error = False

    def __call__(self, action):
        self.calls.append(action)
        if self.raise_error:
            raise TimeoutError("simulated uncertain submission")
        return {"status": self.status, "evidence": {"fake_executor": True}}


class GateDeniedExecutor:
    def __init__(self) -> None:
        self.calls = 0

    def __call__(self, action):
        self.calls += 1
        raise SessionWriteDenied("multiplayer gate denied after preflight")


class MilitaryServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.store = DurableMilitaryStore(Path(self.tmp.name))
        self.executor = FakeExecutor()
        self.service = MilitaryService(
            self.store,
            executor=self.executor,
            authority=authority(),
        )
        self.service.movement_port = synthetic_movement_port(
            lambda action: self.service.executor(action)
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_direct_military_observation_and_explicit_edges(self) -> None:
        world = self.service._coerce_world(
            observation(
                systems=[
                    system(1, [2], owned=True),
                    system(2, [], owned=False),
                ],
                fleets=[fleet(10, 1), fleet(11, 2)],
            ),
            session_id="session-1",
            country_id=0,
        )
        self.assertEqual(world.controlled_systems, frozenset({1}))
        self.assertTrue(world.graph.has_edge(1, 2))
        self.assertFalse(world.graph.has_edge(2, 1))
        self.assertIsNone(world.route(2, 1))

    def test_create_requires_real_edges_and_valid_flanks(self) -> None:
        world = observation(
            systems=[
                system(1, [2], owned=True),
                system(2, [], owned=False),
            ],
            fleets=[fleet(10, 1), fleet(11, 1)],
        )
        with self.assertRaises(MilitaryError):
            self.service.create(
                "session-1",
                0,
                intent(
                    start_system_id=2,
                    endpoint_system_id=1,
                    attack_line=[2, 1],
                    flank_system_ids=[],
                ),
                world,
            )
        with self.assertRaises(MilitaryError):
            self.service.create(
                "session-1",
                0,
                intent(flank_system_ids=[99]),
                plan_tree(),
            )

    def test_accepted_is_not_arrived_and_control_is_not_arrival(self) -> None:
        created = self.service.create("session-1", 0, intent(), plan_tree())
        self.assertEqual(created["status"], "ACTIVE_TASK")
        self.assertFalse(created["native_follow"]["supported"])

        first = self.service.tick("session-1", 0, world=plan_tree())
        operation = first["operations"][0]
        self.assertEqual(len(self.executor.calls), 2)
        self.assertTrue(
            all(
                action.target.destination_system_id == 4
                for action in self.executor.calls
            )
        )
        self.assertEqual(operation["accepted"][0]["state"], "ACCEPTED")
        self.assertEqual(operation["arrived"], {})
        self.assertTrue(operation["accepted_not_arrived"])
        self.assertTrue(operation["reserved"])
        self.assertFalse(operation["progress"]["assault_done"])

        arrived_world = observation(
            systems=[
                system(1, [2], owned=True),
                system(2, [1, 4]),
                system(3, [4], owned=True),
                system(4, [2, 3, 5]),
                system(5, [4], owned=True),
            ],
            fleets=[
                fleet(10, 1, 100),
                fleet(11, 4, 80),
                fleet(12, 1, 40),
            ],
        )
        second = self.service.tick("session-1", 0, world=arrived_world)
        operation = second["operations"][0]
        self.assertIn("11", operation["arrived"])
        self.assertFalse(operation["arrived"]["11"]["control_observed"])
        self.assertFalse(operation["progress"]["assault_done"])
        self.assertEqual(len(self.executor.calls), 2)

        controlled_world = observation(
            systems=[
                system(1, [2], owned=True),
                system(2, [1, 4]),
                system(3, [4], owned=True),
                system(4, [2, 3, 5], owned=True),
                system(5, [4], owned=True),
            ],
            fleets=[
                fleet(10, 1, 100),
                fleet(11, 4, 80),
                fleet(12, 1, 40),
            ],
        )
        third = self.service.tick("session-1", 0, world=controlled_world)
        operation = third["operations"][0]
        self.assertTrue(operation["progress"]["assault_done"])
        self.assertTrue(operation["progress"]["operation_done"])
        self.assertEqual(operation["status"], "ACTIVE_TASK")
        self.assertIn("control remains ACTIVE_TASK", " ".join(operation["warnings"]))

    def test_release_task_and_human_ai_handoff_are_distinct(self) -> None:
        self.service.create("session-1", 0, intent(), plan_tree())
        released = self.service.release(
            "session-1",
            0,
            "op-1",
            scope="task",
            group_id="assault",
        )
        self.assertEqual(released["status"], "PENDING_FOR_TASK")
        self.assertEqual(released["handoff"], None)

        pending = self.service.release(
            "session-1",
            0,
            "op-1",
            scope="control",
            group_id="assault",
            assign_to="human_ai",
        )
        self.assertFalse(pending["release"]["released"])
        self.assertTrue(pending["release"]["pending_unsupported"])
        self.assertEqual(pending["status"], "PENDING_FOR_TASK")
        self.assertEqual(pending["handoff"]["state"], "pending_unsupported")
        self.assertFalse(pending["handoff"]["transferred"])

        local = self.service.release(
            "session-1",
            0,
            "op-1",
            scope="control",
            group_id="assault",
        )
        self.assertTrue(local["release"]["released"])
        self.assertFalse(local["release"]["transferred"])
        self.assertEqual(local["status"], "IDLE")
        self.assertTrue(
            native_ai_may_execute(
                FleetControl(10, state=ControlState.IDLE),
                empire_kind="llm",
            )
        )

    def test_human_ai_handoff_requires_actual_accepted_callback(self) -> None:
        self.service.create("session-1", 0, intent(), plan_tree())
        accepted = self.service.release(
            "session-1",
            0,
            "op-1",
            scope="control",
            group_id="assault",
            assign_to="human_ai",
            handoff_executor=lambda request: {"status": "confirmed_by_packet"},
        )
        self.assertTrue(accepted["release"]["released"])
        self.assertFalse(accepted["release"]["transferred"])
        self.assertEqual(accepted["handoff"]["state"], "accepted")
        self.assertFalse(accepted["handoff"]["verified_by_save"])
        self.assertTrue(accepted["handoff"]["accepted_not_verified"])
        self.assertEqual(accepted["status"], "IDLE")

    def test_unknown_executor_is_not_retried_blindly(self) -> None:
        self.service.create("session-1", 0, intent(), plan_tree())
        self.executor.raise_error = True
        first = self.service.tick("session-1", 0, world=plan_tree())
        operation = first["operations"][0]
        initial_calls = len(self.executor.calls)
        self.assertEqual(initial_calls, 2)
        self.assertEqual(operation["commands"][-1]["state"], "UNKNOWN")
        self.assertIn("11", operation["reserved"])
        second = self.service.tick("session-1", 0, world=plan_tree())
        self.assertEqual(len(self.executor.calls), initial_calls)
        self.assertEqual(second["operations"][0]["commands"][-1]["state"], "UNKNOWN")
        released = self.service.release(
            "session-1", 0, "op-1", scope="task", group_id="assault"
        )
        self.assertEqual(released["commands"][-1]["state"], "ORPHANED")

    def test_gate_denial_after_preflight_reserves_nothing_and_resumes(self) -> None:
        denied = GateDeniedExecutor()
        service = MilitaryService(self.store, executor=denied, authority=authority())
        service.movement_port = synthetic_movement_port(
            lambda action: service.executor(action)
        )
        service.create("session-1", 0, intent(), plan_tree())
        first = service.tick("session-1", 0, world=plan_tree())
        operation = first["operations"][0]
        self.assertGreaterEqual(denied.calls, 1)
        self.assertEqual(operation["commands"], [])
        self.assertEqual(operation["reserved"], {})
        self.assertTrue(operation["desired"]["11"])
        self.assertTrue(
            any("session write denied" in warning for warning in operation["warnings"])
        )
        accepted = FakeExecutor()
        service.executor = accepted
        second = service.tick("session-1", 0, world=plan_tree())
        self.assertEqual(len(second["operations"][0]["commands"]), 2)
        self.assertEqual(len(second["operations"][0]["reserved"]), 2)
        self.assertEqual(len(accepted.calls), 2)

    def test_handoff_gate_denial_is_not_a_transfer(self) -> None:
        self.service.create("session-1", 0, intent(), plan_tree())

        def deny_handoff(request):
            raise SessionWriteDenied("multiplayer gate denied before handoff")

        denied = self.service.release(
            "session-1",
            0,
            "op-1",
            scope="control",
            group_id="assault",
            assign_to="human_ai",
            handoff_executor=deny_handoff,
        )
        self.assertFalse(denied["release"]["released"])
        self.assertTrue(denied["release"]["authority_denied"])
        self.assertFalse(denied["release"]["transferred"])
        self.assertEqual(denied["handoff"]["state"], "authority_denied")
        self.assertEqual(denied["status"], "ACTIVE_TASK")

        accepted = self.service.release(
            "session-1",
            0,
            "op-1",
            scope="control",
            group_id="assault",
            assign_to="human_ai",
            handoff_executor=lambda request: {"status": "confirmed_by_packet"},
        )
        self.assertTrue(accepted["release"]["released"])
        self.assertEqual(accepted["handoff"]["state"], "accepted")

    def test_current_move_port_owns_movement_capability_not_generic_executor(
        self,
    ) -> None:
        class NoMoveTools:
            tools = ()

        self.service.create("session-1", 0, intent(), plan_tree())
        blocked = self.service.tick(
            "session-1",
            0,
            world=plan_tree(),
            capabilities=NoMoveTools(),
        )
        self.assertEqual(len(blocked["operations"][0]["commands"]), 2)
        self.assertEqual(len(blocked["operations"][0]["reserved"]), 2)
        resumed = self.service.tick("session-1", 0, world=plan_tree())
        self.assertEqual(len(resumed["operations"][0]["commands"]), 2)
        self.assertEqual(len(self.executor.calls), 2)

    def test_flagship_loss_freezes_anchor_and_successor_must_arrive(self) -> None:
        group = {
            "group_id": "assault",
            "role": "ASSAULT",
            "flagship_fleet_id": 10,
            "member_fleet_ids": [11, 12],
            "formation_level": 2,
            "anchor_system_id": 1,
        }
        self.service.create(
            "session-1",
            0,
            intent(groups=[group]),
            plan_tree(),
        )
        dead_flagship = observation(
            systems=[
                system(1, [2], owned=True),
                system(2, [1, 4]),
                system(3, [4], owned=True),
                system(4, [2, 3, 5]),
                system(5, [4], owned=True),
            ],
            fleets=[
                fleet(10, 1, 100, ship_count=0, available=False),
                fleet(11, 1, 80),
                fleet(12, 1, 40),
            ],
        )
        first = self.service.tick("session-1", 0, world=dead_flagship)
        group_state = first["operations"][0]["groups"]["assault"]
        self.assertEqual(group_state["operational_state"], "SUCCESSION")
        self.assertEqual(group_state["successor_fleet_id"], 11)
        self.assertEqual(group_state["anchor_system_id"], 1)

        successor_at_anchor = observation(
            systems=[
                system(1, [2], owned=True),
                system(2, [1, 4]),
                system(3, [4], owned=True),
                system(4, [2, 3, 5]),
                system(5, [4], owned=True),
            ],
            fleets=[
                fleet(10, 1, 100, ship_count=0, available=False),
                fleet(11, 1, 80),
                fleet(12, 1, 40),
            ],
        )
        second = self.service.tick("session-1", 0, world=successor_at_anchor)
        group_state = second["operations"][0]["groups"]["assault"]
        self.assertEqual(group_state["operational_state"], "READY")
        self.assertEqual(group_state["flagship_fleet_id"], 11)
        self.assertNotIn(11, group_state["member_fleet_ids"])
        self.assertNotIn("10", group_state["controls"])

    def test_group_draft_can_be_used_by_operation_create(self) -> None:
        draft = self.service.create_group(
            "session-1",
            0,
            {
                "group_id": "draft-assault",
                "role": "ASSAULT",
                "flagship_fleet_id": 10,
                "member_fleet_ids": [11],
                "formation_level": 2,
                "anchor_system_id": 1,
            },
            world=plan_tree(),
        )
        self.assertEqual(draft["status"], "DRAFT")
        status = self.service.status("session-1", 0)
        self.assertTrue(
            any(group["group_id"] == "draft-assault" for group in status["groups"])
        )
        created = self.service.create(
            "session-1",
            0,
            intent(operation_id="op-draft", groups=[draft["group"]]),
            plan_tree(),
        )
        self.assertEqual(created["operation_id"], "op-draft")
        self.assertIn("draft-assault", created["groups"])
        summary = self.service.status("session-1", 0)
        self.assertFalse(
            any(
                group["group_id"] == "draft-assault" and group.get("status") == "DRAFT"
                for group in summary["groups"]
            )
        )

    def test_platform_ui_edit_payload_and_group_only_create(self) -> None:
        draft = self.service.create(
            "session-1",
            0,
            {
                "group_id": "ui-group",
                "role": "ASSAULT",
                "flagship_fleet_id": 10,
                "member_fleet_ids": [11],
                "formation_level": 2,
                "anchor_system_id": None,
                "allow_emergency_reserve": False,
            },
            plan_tree(),
        )
        self.assertEqual(draft["status"], "DRAFT")
        self.service.create(
            "session-1",
            0,
            intent(operation_id="ui-op", groups=[draft["group"]]),
            plan_tree(),
        )
        edited = self.service.edit(
            "session-1",
            0,
            "ui-op",
            world=plan_tree(),
            name="Renamed operation",
            attack_line=[1, 2, 4],
            flank_system_ids=[5],
            required_power=50,
            direction="advance",
        )
        self.assertEqual(edited["name"], "Renamed operation")
        self.assertEqual(
            next(task for task in edited["plan"]["tasks"] if task["role"] == "ASSAULT")[
                "required_power"
            ],
            50.0,
        )
        released = self.service.release(
            "session-1",
            0,
            scope="control",
            group_id="ui-group",
        )
        self.assertEqual(released["operation_id"], "ui-op")
        self.assertTrue(released["release"]["released"])

    def test_group_can_be_attached_to_existing_operation(self) -> None:
        first = {
            "group_id": "assault",
            "role": "ASSAULT",
            "flagship_fleet_id": 10,
            "member_fleet_ids": [11],
            "formation_level": 2,
            "anchor_system_id": 1,
        }
        self.service.create(
            "session-1",
            0,
            intent(groups=[first]),
            plan_tree(),
        )
        attached = self.service.create_group(
            "session-1",
            0,
            {
                "group_id": "follow",
                "role": "FOLLOW_ON",
                "flagship_fleet_id": 12,
                "member_fleet_ids": [],
                "formation_level": 2,
                "anchor_system_id": 1,
            },
            operation_id="op-1",
            world=plan_tree(),
        )
        self.assertIn("follow", attached["groups"])
        self.assertEqual(attached["groups"]["follow"]["role"], "FOLLOW_ON")

    def test_state_is_durable_and_country_partitioned(self) -> None:
        self.service.create("session-1", 0, intent(), plan_tree())
        reopened = MilitaryService(self.store)
        status = reopened.status("session-1", 0, "op-1")
        self.assertEqual(status["operation_id"], "op-1")
        other = reopened.status("session-1", 1)
        self.assertEqual(other["operations"], [])

    def test_direction_and_flank_sides_roundtrip(self) -> None:
        world = observation(
            systems=[
                system(1, [2], owned=True),
                system(2, [1, 4]),
                system(3, [4], owned=True),
                system(4, [2, 3, 5, 6]),
                system(5, [4], owned=True),
                system(6, [4], owned=True),
            ],
            fleets=[
                fleet(10, 1, 100),
                fleet(11, 1, 80),
                fleet(12, 1, 40),
            ],
        )
        created = self.service.create(
            "session-1",
            0,
            intent(
                direction="advance",
                flank_system_ids=[5, 6],
                left_flank_system_ids=[5],
                right_flank_system_ids=[6],
            ),
            world,
        )
        self.assertEqual(created["plan"]["direction"], "advance")
        self.assertEqual(created["plan"]["left_flank_system_ids"], [5])
        self.assertEqual(created["plan"]["right_flank_system_ids"], [6])
        self.assertEqual(created["plan"]["flank_system_ids"], [5, 6])

        edited = self.service.edit(
            "session-1",
            0,
            "op-1",
            world=world,
            direction="advance",
            flank_system_ids=[5],
            left_flank_system_ids=[5],
            right_flank_system_ids=[],
        )
        self.assertEqual(edited["plan"]["left_flank_system_ids"], [5])
        self.assertEqual(edited["plan"]["right_flank_system_ids"], [])
        self.assertEqual(edited["plan"]["flank_system_ids"], [5])
        self.assertNotIn(
            "flank:6",
            {task["task_id"] for task in edited["plan"]["tasks"]},
        )

        reopened = MilitaryService(self.store)
        persisted = reopened.status("session-1", 0, "op-1")
        self.assertEqual(persisted["plan"]["direction"], "advance")
        self.assertEqual(persisted["plan"]["left_flank_system_ids"], [5])
        self.assertEqual(persisted["plan"]["right_flank_system_ids"], [])

    def test_unsupported_direction_is_rejected_on_create_and_edit(self) -> None:
        for value in ("withdraw", "hold", "flank"):
            with self.assertRaises(MilitaryError):
                self.service.create(
                    "session-1",
                    0,
                    intent(direction=value),
                    plan_tree(),
                )
        self.service.create("session-1", 0, intent(), plan_tree())
        with self.assertRaises(MilitaryError):
            self.service.edit(
                "session-1",
                0,
                "op-1",
                world=plan_tree(),
                direction="withdraw",
            )
        self.assertEqual(
            self.service.status("session-1", 0, "op-1")["plan"]["direction"],
            "advance",
        )

    def test_legacy_unsupported_direction_is_visible_and_paused(self) -> None:
        self.service.create("session-1", 0, intent(), plan_tree())
        state = self.store.load("session-1", 0)
        record = state.operation("op-1")
        record.plan = replace(record.plan, direction=CampaignDirection.WITHDRAW)
        self.store.save(state)

        status = self.service.status("session-1", 0, "op-1")
        self.assertEqual(status["plan"]["direction"], "withdraw")
        self.assertFalse(status["direction"]["supported"])
        self.assertEqual(status["direction"]["state"], "unsupported_paused")
        self.assertTrue(any("unsupported" in warning for warning in status["warnings"]))
        ticked = self.service.tick("session-1", 0, world=plan_tree())
        operation = ticked["operations"][0]
        self.assertEqual(operation["commands"], [])
        self.assertEqual(operation["reserved"], {})
        self.assertEqual(len(self.executor.calls), 0)


if __name__ == "__main__":
    unittest.main()
