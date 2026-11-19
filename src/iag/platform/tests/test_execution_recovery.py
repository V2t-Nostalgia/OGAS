from __future__ import annotations

import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import PropertyMock, patch

from iag.platform.execution import PlatformExecutor
from iag.platform.session_policy import SessionWriteDenied
from iag.platform.store import PlatformStore
from iag.stellaris.execution.action_registry import (
    ActionRisk,
    MoveFleetTarget,
    ResearchTarget,
)
from iag.stellaris.execution.broker import (
    CandidateIdentity,
    ExecutionAuthority,
    PreparedAction,
    SourceSnapshot,
)


class FakeIndex:
    def numeric_map(self, name):
        if name == "country":
            return {0: "type=default", 1: "type=default"}
        return {}

    def player_countries(self):
        return [0]


class FakeSnapshot:
    def __init__(self, sha256, *, fleets=None, research=None, campaign="session-1"):
        self.identity = SimpleNamespace(sha256=sha256, campaign_id=campaign)
        self.index = FakeIndex()
        self.fleets = fleets or []
        self.research = research or {}

    def fleet_profile(self, *, owner=None):
        return {"owner_country_id": owner, "fleets": self.fleets, "systems": []}

    def research_profile(self, *, owner=None):
        return {"owner_country_id": owner, "fields": self.research}


class FakeObservations:
    def __init__(self, snapshot, *, revision, timeline=0, game_date="2200.01.01"):
        self._lock = threading.RLock()
        self.snapshot = snapshot
        self.revision = revision
        self.timeline = timeline
        self.game_date = game_date


class FakeGate:
    def check(self, *args, **kwargs):
        return None


class FakeResult:
    def __init__(self, status="provisional_pending_save", evidence=None):
        self.status = status
        self.evidence = evidence or {}

    def model_dump(self, mode="json"):
        return {
            "status": self.status,
            "evidence": self.evidence,
            "summary_zh": "" if self.status != "failed" else "failed",
        }


class FakeBroker:
    def __init__(self):
        self.execute_calls = 0
        self.poll_result = None
        self.poll_error = None

    def execute(self, action):
        self.execute_calls += 1
        return FakeResult()

    def poll_pending(self, request_id):
        if self.poll_error is not None:
            raise self.poll_error
        return self.poll_result


def move_action(request_id="request-1", *, campaign="session-1", country=0):
    target = MoveFleetTarget(fleet_id=10, destination_system_id=2)
    source = SourceSnapshot(
        campaign_id=campaign,
        revision=1,
        save_sha256="a" * 64,
        game_date="2200.01.01",
    )
    return PreparedAction(
        request_id=request_id,
        action_intent_id=request_id,
        application_id="fleet_operations",
        action_type="move_fleet",
        target=target,
        candidate=CandidateIdentity.for_target(request_id, target),
        source_snapshot=source,
        authority=ExecutionAuthority(
            application_id="fleet_operations",
            actor_country_id=country,
            execution_authorized=True,
            granted_action_types=("move_fleet",),
            allowed_risk_classes=tuple(ActionRisk),
        ),
    )


def research_action(request_id="request-r"):
    target = ResearchTarget(area="physics", technology_id="tech_lasers_1")
    source = SourceSnapshot(
        campaign_id="session-1",
        revision=1,
        save_sha256="a" * 64,
        game_date="2200.01.01",
    )
    return PreparedAction(
        request_id=request_id,
        action_intent_id=request_id,
        application_id="economy_governance",
        action_type="start_research",
        target=target,
        candidate=CandidateIdentity.for_target(request_id, target),
        source_snapshot=source,
        authority=ExecutionAuthority(
            application_id="economy_governance",
            actor_country_id=0,
            execution_authorized=True,
            granted_action_types=("start_research",),
            allowed_risk_classes=tuple(ActionRisk),
        ),
    )


class ExecutionRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.store = PlatformStore(self.root / "platform.sqlite3")
        self.gate = FakeGate()
        self.config = lambda country: {
            "execution_authorized": True,
            "allowed_actions": ["move_fleet", "start_research", "stop_research"],
        }

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

    def executor(self, observations, broker):
        executor = PlatformExecutor(
            self.store,
            observations,
            self.gate,
            dict,
            self.config,
        )
        return executor, patch.object(
            PlatformExecutor,
            "broker",
            new_callable=PropertyMock,
            return_value=broker,
        )

    @staticmethod
    def request(request_id="request-1"):
        return SimpleNamespace(
            session_id="session-1",
            country_id=0,
            idempotency_key=request_id,
        )

    def later_move_observations(
        self, *, system_id=2, timeline=0, revision=2, sha="b" * 64
    ):
        return FakeObservations(
            FakeSnapshot(
                sha,
                fleets=[
                    {
                        "fleet_id": 10,
                        "movement": {
                            "current_system_id": system_id,
                            "target_system_id": None,
                            "state": "move_idle",
                        },
                    }
                ],
            ),
            revision=revision,
            timeline=timeline,
        )

    def submit(self, action, observations=None, broker=None):
        observations = observations or FakeObservations(
            FakeSnapshot("a" * 64), revision=1
        )
        broker = broker or FakeBroker()
        executor, broker_patch = self.executor(observations, broker)
        with broker_patch:
            receipt = executor.submit_prepared(action)
        self.assertTrue(receipt["accepted"])
        self.assertFalse(receipt["verified"])
        return receipt, broker

    def test_restart_pending_move_converges_from_exact_later_save(self):
        receipt, broker = self.submit(move_action())
        later = self.later_move_observations()
        restarted, poll_patch = self.executor(later, broker)
        request = self.request()
        with poll_patch:
            verified = restarted.verify(
                request, SimpleNamespace(run_id=receipt["run_id"])
            )
        self.assertTrue(verified["verified"], verified)
        self.assertEqual(
            verified["evidence"]["verification"], "later_save_exact_postcondition"
        )
        self.assertEqual(verified["evidence"]["action_type"], "move_fleet")
        self.assertEqual(broker.execute_calls, 1)
        row = self.store.execution("request-1")
        self.assertEqual(row["result"]["status"], "confirmed_by_save")
        self.assertTrue(row["result"]["verified"])

    def test_arbitrary_activity_does_not_confirm_move(self):
        receipt, broker = self.submit(move_action())
        later = self.later_move_observations(system_id=3)
        restarted, poll_patch = self.executor(later, broker)
        with poll_patch:
            verified = restarted.verify(
                self.request(), SimpleNamespace(run_id=receipt["run_id"])
            )
        self.assertIsNone(verified)
        self.assertEqual(broker.execute_calls, 1)
        self.assertEqual(
            self.store.execution("request-1")["result"]["status"],
            "provisional_pending_save",
        )

    def test_wrong_timeline_does_not_confirm(self):
        receipt, broker = self.submit(move_action())
        later = self.later_move_observations(timeline=1)
        restarted, poll_patch = self.executor(later, broker)
        with poll_patch:
            verified = restarted.verify(
                self.request(), SimpleNamespace(run_id=receipt["run_id"])
            )
        self.assertIsNone(verified)
        self.assertEqual(broker.execute_calls, 1)

    def test_missing_research_observation_does_not_confirm_stop(self):
        action = research_action().model_copy(update={"action_type": "stop_research"})
        receipt, broker = self.submit(action)
        later = FakeObservations(FakeSnapshot("b" * 64, research={}), revision=2)
        restarted, poll_patch = self.executor(later, broker)
        with poll_patch:
            self.assertIsNone(
                restarted.verify(
                    self.request("request-r"), SimpleNamespace(run_id=receipt["run_id"])
                )
            )

    def test_same_revision_or_hash_does_not_confirm(self):
        receipt, broker = self.submit(move_action())
        same_revision = self.later_move_observations(revision=1)
        restarted, poll_patch = self.executor(same_revision, broker)
        with poll_patch:
            self.assertIsNone(
                restarted.verify(
                    self.request(), SimpleNamespace(run_id=receipt["run_id"])
                )
            )
        same_hash = self.later_move_observations(sha="a" * 64)
        restarted, poll_patch = self.executor(same_hash, broker)
        with poll_patch:
            self.assertIsNone(
                restarted.verify(
                    self.request(), SimpleNamespace(run_id=receipt["run_id"])
                )
            )
        self.assertEqual(broker.execute_calls, 1)

    def test_exact_current_research_converges(self):
        receipt, broker = self.submit(research_action())
        later = FakeObservations(
            FakeSnapshot(
                "c" * 64,
                research={
                    "physics": {
                        "current": {
                            "technology_id": "tech_lasers_1",
                            "progress": 12.0,
                        }
                    }
                },
            ),
            revision=2,
        )
        restarted, poll_patch = self.executor(later, broker)
        with poll_patch:
            verified = restarted.verify(
                self.request("request-r"), SimpleNamespace(run_id=receipt["run_id"])
            )
        self.assertTrue(verified["verified"], verified)
        self.assertEqual(
            verified["evidence"]["observed"]["current_technology_id"], "tech_lasers_1"
        )
        self.assertEqual(broker.execute_calls, 1)

    def test_different_current_research_does_not_confirm(self):
        receipt, broker = self.submit(research_action())
        later = FakeObservations(
            FakeSnapshot(
                "c" * 64,
                research={"physics": {"current": {"technology_id": "tech_shields_1"}}},
            ),
            revision=2,
        )
        restarted, poll_patch = self.executor(later, broker)
        with poll_patch:
            self.assertIsNone(
                restarted.verify(
                    self.request("request-r"), SimpleNamespace(run_id=receipt["run_id"])
                )
            )
        self.assertEqual(broker.execute_calls, 1)

    def test_gate_denial_keeps_pending_not_failed(self):
        receipt, broker = self.submit(move_action())
        broker.poll_error = SessionWriteDenied("write gate denied")
        restarted, poll_patch = self.executor(self.later_move_observations(), broker)
        with poll_patch:
            self.assertIsNone(
                restarted.verify(
                    self.request(), SimpleNamespace(run_id=receipt["run_id"])
                )
            )
        row = self.store.execution("request-1")
        self.assertEqual(row["result"]["status"], "provisional_pending_save")
        self.assertEqual(broker.execute_calls, 1)


if __name__ == "__main__":
    unittest.main()
