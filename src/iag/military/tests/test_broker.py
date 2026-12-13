from __future__ import annotations

import unittest

from iag.military import (
    AuthorityError,
    MilitaryError,
    MilitaryWorldView,
    NativeBrokerAdapter,
)
from iag.military.tests.support import (
    SNAPSHOT,
    fleet,
    observation,
    synthetic_movement_port,
    system,
)
from iag.platform.session_policy import SessionWriteDenied
from iag.stellaris.execution.action_registry import (
    ActionRisk,
    MoveFleetTarget,
)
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


class BrokerAdapterTests(unittest.TestCase):
    def adapter(self, executor):
        return NativeBrokerAdapter(
            executor, movement_port=synthetic_movement_port(executor)
        )

    def world(self) -> MilitaryWorldView:
        return MilitaryWorldView.from_observation(
            observation(
                systems=[
                    system(1, [2], owned=True),
                    system(2, [1], owned=False),
                ],
                fleets=[fleet(10, 1), fleet(11, 1)],
            )
        )

    def test_prepares_real_move_with_authority_and_snapshot(self) -> None:
        adapter = self.adapter(lambda action: {"status": "confirmed_by_packet"})
        action = adapter.prepare_move(
            self.world(),
            fleet_id=10,
            destination_system_id=2,
            request_id="request-1",
            intent_id="intent-1",
            authority=authority(),
        )
        self.assertIsInstance(action.target, MoveFleetTarget)
        self.assertEqual(action.target.fleet_id, 10)
        self.assertEqual(action.target.destination_system_id, 2)
        self.assertEqual(action.source_snapshot.save_sha256, SNAPSHOT)
        outcome = adapter.execute(action)
        self.assertTrue(outcome.accepted)
        self.assertFalse(outcome.evidence.get("arrival", False))

    def test_wrong_actor_authority_is_rejected_before_submit(self) -> None:
        adapter = self.adapter(lambda action: {"status": "confirmed_by_packet"})
        with self.assertRaises(AuthorityError):
            adapter.prepare_move(
                self.world(),
                fleet_id=10,
                destination_system_id=2,
                request_id="request-2",
                intent_id="intent-2",
                authority=authority(1),
            )

    def test_no_observed_route_is_rejected(self) -> None:
        world = MilitaryWorldView.from_observation(
            observation(
                systems=[
                    system(1, [], owned=True),
                    system(2, [], owned=False),
                ],
                fleets=[fleet(10, 1)],
            )
        )
        adapter = self.adapter(lambda action: {"status": "confirmed_by_packet"})
        with self.assertRaises(MilitaryError):
            adapter.prepare_move(
                world,
                fleet_id=10,
                destination_system_id=2,
                request_id="request-3",
                intent_id="intent-3",
                authority=authority(),
            )

    def test_session_write_denied_becomes_authority_error(self) -> None:
        adapter = self.adapter(
            lambda action: (_ for _ in ()).throw(
                SessionWriteDenied("multiplayer gate denied after preflight")
            )
        )
        action = adapter.prepare_move(
            self.world(),
            fleet_id=10,
            destination_system_id=2,
            request_id="request-4",
            intent_id="intent-4",
            authority=authority(),
        )
        with self.assertRaises(AuthorityError):
            adapter.execute(action)


if __name__ == "__main__":
    unittest.main()
