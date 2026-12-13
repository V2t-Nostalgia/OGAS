from __future__ import annotations

import shutil
import tempfile
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from iag.harness.contracts import (
    AgentRole,
    HarnessAction,
    PlanTask,
    StructuredPlan,
    SubmissionReceipt,
    VerificationResult,
)
from iag.harness.native import NativeHarnessAdapter
from iag.harness.runtime import AgentHarness
from iag.harness.tests._fixtures import full_config, observation


def outcome(tier, run_id="harness-receipt"):
    return Mock(outcome_tier=tier, run_id=run_id, evidence={},
                model_dump=Mock(return_value={"outcome_tier": tier}))


def task(node_id: str, depends_on: list[str] | None = None) -> PlanTask:
    return PlanTask(
        node_id=node_id,
        title=node_id,
        objective="Execute once",
        due="immediate",
        depends_on=depends_on or [],
        action=HarnessAction(
            action_type="build_building",
            target_id="planet-1",
            arguments={"building": "building_lab_1"},
        ),
    )


def plan_with_tasks(*tasks: PlanTask) -> StructuredPlan:
    return StructuredPlan(
        plan_id="plan-1",
        title="Consumption plan",
        objective="Exercise terminal consumption",
        role=AgentRole.ECONOMY,
        tasks=list(tasks),
    )


class NativeConsumptionAdapterTests(unittest.TestCase):
    def setUp(self):
        self.service = Mock(campaign_id="world", authority=SimpleNamespace(
            actor_country_id=16777219, application_id="fleet_operations"))
        self.adapter = NativeHarnessAdapter(
            {("world", "16777219", "fleet_operations"): self.service},
            application_id="fleet_operations", domain="military")
        self.request = SimpleNamespace(session_id="world", country_id="16777219",
            application_id="fleet_operations", arguments={"instance_id": "a" * 32},
            idempotency_key="intent", action_type="native_fixture")
        self.service._offer_action.return_value = SimpleNamespace(action_type="native_fixture")

    def test_consumption_submit_is_accepted_but_never_verified(self):
        self.service.execute_instance.return_value = outcome("consumption_verified")
        receipt = self.adapter.submit(self.request)
        self.assertTrue(receipt.accepted)
        self.assertFalse(receipt.verified)
        self.assertEqual(receipt.evidence["outcome_tier"], "consumption_verified")
        self.assertEqual(self.service.execute_instance.call_count, 1)

    def test_consumption_verification_is_terminal_without_effect_or_failure(self):
        self.service.execute_instance.return_value = outcome("consumption_verified")
        receipt = self.adapter.submit(self.request)
        self.service.execute_recorded_instance.return_value = outcome("consumption_verified")
        result = self.adapter.verify(self.request, receipt)
        self.assertEqual(result.state, "consumed")
        self.assertFalse(result.verified)
        self.assertIsNone(result.error)
        self.assertEqual(result.evidence["outcome_tier"], "consumption_verified")

    def test_normal_effect_and_pending_verification_unchanged(self):
        self.service.execute_instance.return_value = outcome("dispatched")
        receipt = self.adapter.submit(self.request)
        self.assertTrue(receipt.accepted)
        self.assertFalse(receipt.verified)
        self.service.execute_recorded_instance.return_value = outcome("dispatched")
        self.assertEqual(self.adapter.verify(self.request, receipt).state, "pending")
        self.service.execute_recorded_instance.return_value = outcome("effect_verified")
        verified = self.adapter.verify(self.request, receipt)
        self.assertTrue(verified.verified)
        self.assertEqual(verified.state, "verified")
        self.assertEqual(self.service.execute_instance.call_count, 1)

    def test_reconcile_accepts_consumption_without_promoting_it(self):
        self.service.execute_recorded_instance.return_value = outcome(
            "consumption_verified", run_id="play-" + "a" * 32)
        receipt = self.adapter.reconcile(self.request)
        self.assertIsNotNone(receipt)
        self.assertTrue(receipt.accepted)
        self.assertFalse(receipt.verified)
        self.assertTrue(receipt.evidence["reconciled_read_only"])
        self.assertEqual(receipt.evidence["outcome_tier"], "consumption_verified")
        self.service.execute_instance.assert_not_called()


class ConsumptionTerminalRuntimeTests(unittest.TestCase):
    def setUp(self):
        # tempfile.mkdtemp directories are non-inheriting (mode 700) on Windows,
        # which denies sqlite writes under restricted runtimes. A plain mkdir
        # directory inherits permissions exactly like the store expects.
        self.temporary = Path(tempfile.gettempdir()) / ("ogas-consumption-" + uuid.uuid4().hex)
        self.temporary.mkdir()
        self.addCleanup(shutil.rmtree, self.temporary, True)
        self.submissions: list = []

        def submit(request):
            self.submissions.append(request)
            return SubmissionReceipt(
                accepted=True,
                verified=False,
                run_id="play-handle",
                evidence={
                    "outcome_tier": "consumption_verified",
                    "instance_id": "handle-1",
                    "offered_parameters": {"building": "building_lab_1"},
                },
            )

        self.verify_results = []
        self.harness = AgentHarness(
            self.temporary / "harness.sqlite3",
            full_config(),
            submit_callback=submit,
            verify_callback=lambda request, receipt: self.verify_results.pop(0),
        )
        self.harness.register_empire("s", "c")

    def persist_and_submit(self, *tasks):
        self.harness.plan_book.persist("s", "c", plan_with_tasks(*tasks), current_date="2200.01.01")
        return self.harness.tick("s", "c", observation(), run_models=False)

    def test_concurrent_consumption_and_verification_have_one_terminal_record(self):
        from concurrent.futures import ThreadPoolExecutor
        from contextlib import contextmanager
        from threading import Barrier, local
        from unittest.mock import patch
        from iag.harness.storage import HarnessStoreError

        self.persist_and_submit(task("only"))
        intent_id = self.submissions[0].intent_id
        store = self.harness.store
        connect = store.connect
        barrier = Barrier(2)
        participant = local()

        @contextmanager
        def synchronized_connect(*, immediate=False):
            if immediate and not getattr(participant, "started", False):
                participant.started = True
                barrier.wait(timeout=10)
            with connect(immediate=immediate) as connection:
                yield connection

        def close(write):
            try:
                return write()["state"]
            except HarnessStoreError:
                return "already_closed"

        with patch.object(store, "connect", synchronized_connect), ThreadPoolExecutor(2) as pool:
            results = [pool.submit(close, write) for write in (
                lambda: store.record_consumption(intent_id),
                lambda: store.record_verification(intent_id, verified=True),
            )]
            states = [result.result(timeout=15) for result in results]
        self.assertEqual(states.count("already_closed"), 1)
        committed = next(state for state in states if state != "already_closed")
        self.assertEqual(store.intents("s", "c")[0]["state"], committed)
        self.assertEqual(store.schedule("s", "c")[0]["state"], committed)
        events = [row["event"] for row in store.recent_audit("s", "c")]
        self.assertEqual(sum(events.count(key) for key in ("verification_recorded", "consumption_recorded")), 1)

    def test_consumed_intent_is_terminal_without_correction_or_resubmit(self):
        self.verify_results.append(VerificationResult(
            verified=False, state="consumed",
            evidence={"outcome_tier": "consumption_verified"}))
        first = self.persist_and_submit(task("only"))
        self.assertEqual(first.errors, [])
        self.assertEqual(len(self.submissions), 1)
        second = self.harness.tick("s", "c", observation(game_date="2200.01.02", revision=2), run_models=False)
        self.assertEqual(second.errors, [])
        intents = self.harness.store.intents("s", "c")
        self.assertEqual([row["state"] for row in intents], ["consumed"])
        self.assertIsNone(intents[0]["error"])
        receipt = intents[0].get("receipt") or {}
        self.assertEqual(receipt.get("evidence", {}).get("outcome_tier"), "consumption_verified")
        self.assertEqual(receipt.get("evidence", {}).get("offered_parameters"), {"building": "building_lab_1"})
        states = {row["node_id"]: row["state"] for row in self.harness.store.schedule("s", "c")}
        self.assertEqual(states, {"only": "consumed"})
        self.assertEqual(second.consumed, [
            {"intent_id": intents[0]["intent_id"], "verified": False, "state": "consumed"}])
        self.assertEqual(second.verified, [])
        self.assertEqual(second.corrections, [])
        self.assertEqual(self.harness.store.corrections("s", "c", pending_only=True), [])
        third = self.harness.tick("s", "c", observation(game_date="2200.01.03", revision=3), run_models=False)
        self.assertEqual(len(self.submissions), 1)
        self.assertEqual(third.consumed, [])
        self.assertEqual(self.verify_results, [])
        # Replacing the same model plan must retain the terminal scheduled intent.
        self.harness.plan_book.persist("s", "c", plan_with_tasks(task("only")), current_date="2200.01.03")
        self.assertEqual(self.harness.store.schedule("s", "c")[0]["state"], "consumed")
        fourth = self.harness.tick("s", "c", observation(game_date="2200.01.04", revision=4), run_models=False)
        self.assertEqual(fourth.submitted, [])
        self.assertEqual(len(self.submissions), 1)

    def test_consumed_dependency_completion_matches_acceptance_not_movement(self):
        from iag.harness.storage import HarnessStore
        complete = HarnessStore._dependency_complete
        ordinary = {"state": "consumed", "action": {"action_type": "build_building"}}
        movement = {"state": "consumed", "action": {"action_type": "move_fleet"}}
        self.assertTrue(complete(ordinary))
        self.assertFalse(complete(movement))
        self.assertTrue(complete({**ordinary, "state": "accepted"}))
        self.assertFalse(complete({**ordinary, "state": "failed"}))

    def test_normal_effect_verification_unchanged(self):
        self.verify_results.append(VerificationResult(
            verified=True, state="verified", evidence={"outcome_tier": "effect_verified"}))
        self.persist_and_submit(task("only"))
        second = self.harness.tick("s", "c", observation(game_date="2200.01.02", revision=2), run_models=False)
        self.assertEqual(second.errors, [])
        intents = self.harness.store.intents("s", "c")
        self.assertEqual([row["state"] for row in intents], ["verified"])
        self.assertEqual(len(second.verified), 1)
        self.assertEqual(second.consumed, [])

    def test_pending_verification_stays_pending_without_resubmit(self):
        self.verify_results.extend([VerificationResult(verified=False, state="pending"),
                                    VerificationResult(verified=False, state="pending")])
        self.persist_and_submit(task("only"))
        for day in (2, 3):
            result = self.harness.tick("s", "c", observation(game_date=f"2200.01.{day:02d}", revision=day),
                                       run_models=False)
            self.assertEqual(result.errors, [])
        intents = self.harness.store.intents("s", "c")
        self.assertEqual([row["state"] for row in intents], ["accepted"])
        self.assertEqual(len(self.submissions), 1)
        self.assertEqual(self.harness.store.corrections("s", "c", pending_only=True), [])

    def test_uncertain_reconcile_then_consumption_closes_exactly_once(self):
        self.harness.reconcile_callback = lambda request: SubmissionReceipt(
            accepted=True, verified=False, run_id="play-handle",
            evidence={"outcome_tier": "consumption_verified", "reconciled_read_only": True})
        self.verify_results.append(VerificationResult(verified=False, state="consumed", evidence={}))
        first = self.persist_and_submit(task("only"))
        request = self.submissions[0]
        self.harness.store.mark_uncertain(
            {"intent_id": request.intent_id, "session_id": "s", "country_id": "c",
             "role": request.role.value, "plan_id": request.plan_id, "node_id": request.node_id,
             "action_type": request.action_type},
            "interrupted before receipt",
        )
        self.assertEqual(first.errors, [])
        reconciled = self.harness.tick("s", "c", observation(game_date="2200.01.02", revision=2), run_models=False)
        self.assertEqual(reconciled.errors, [])
        self.assertEqual(len(self.submissions), 1)
        closed = self.harness.tick("s", "c", observation(game_date="2200.01.03", revision=3), run_models=False)
        self.assertEqual(closed.errors, [])
        intents = self.harness.store.intents("s", "c")
        self.assertEqual([row["state"] for row in intents], ["consumed"])
        self.assertEqual(self.harness.store.corrections("s", "c", pending_only=True), [])


if __name__ == "__main__":
    unittest.main()
