"""Offline execution/recovery tests; no claim of a real game or Matrix send."""
from __future__ import annotations

import copy
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import PropertyMock, patch

from iag.platform.async_runtime import AsyncRuntime
from iag.platform.diplomacy_war import WAR_GOAL, DiplomacyWarCoordinator
from iag.platform.execution import PlatformExecutor
from iag.platform.store import PlatformStore
from iag.platform.tests.test_execution_recovery import (
    FakeBroker,
    FakeGate,
    FakeObservations,
    FakeResult,
)
from iag.platform.war_observation import changed_postcondition, war_state
from iag.stellaris.execution.action_registry import (
    ActionRegistry,
    ActionRisk,
    ActionSpec,
    BackendId,
    BackendVerification,
    SemanticTarget,
    VerificationState,
)
from iag.stellaris.state.state_index import WorldStateIndex


def world(*, cb=False, war=False, actor=0, target=1, goal=WAR_GOAL, sha="a",
          days_left="360"):
    cb_text = ('{ type="cb_ogas_diplomatic_dispute" owner=0 country=1 '
               f'days_left="{days_left}" }}') if cb else ""
    war_text = (f'7={{ attackers={{ {{call_type=primary country={actor}}} }} '
                f'defenders={{ {{call_type=primary country={target}}} }} '
                f'attacker_war_goal={{ type="{goal}" actor={actor} target={target} war=7 }} '
                'start_date="2200.01.03" }') if war else ""
    text = ('country=\n{\n0={type=default modules={standard_diplomacy_module={casus_belli={'
            + cb_text + '}}}}\n1={type=default}\n2={type=default}\n}\nwar=\n{\n'
            + war_text + '\n}\n')
    return SimpleNamespace(index=WorldStateIndex(text),
                           identity=SimpleNamespace(sha256=sha * 64, campaign_id="s"))


def intent(kind="grant_diplomatic_dispute_cb", *, actor="0", target="1", action_id="cb"):
    return {"id": action_id, "session_id": "s", "actor_country_id": actor,
            "target_country_id": target, "source_mail_id": "ultimatum-1",
            "system_action_type": kind, "effective": "immediately",
            "effectiveAfter": None, "dependency_id": "cb" if kind == "declare_war" else None,
            "parameters": {"war_goal_id": WAR_GOAL} if kind == "declare_war" else {"duration_days": 360}}


class GrantTarget(SemanticTarget):
    target_country_id: int
    duration_days: int


class WarTarget(SemanticTarget):
    target_country_id: int
    war_goal_id: str


class Broker(FakeBroker):
    def __init__(self):
        super().__init__()
        specs = []
        self.application_action_types = {"etc": {"declare_war", "grant_diplomatic_dispute_cb"}}
        for kind, model in (("declare_war", WarTarget), ("grant_diplomatic_dispute_cb", GrantTarget)):
            specs.append(ActionSpec(
                action_type=kind, target_model=model,
                semantic_capability=f"stellaris.action.{kind}.v1",
                risk_class=ActionRisk.IRREVERSIBLE_STATE_CHANGE,
                supported_backends=(BackendId.NATIVE_RUNTIME,),
                broker_enabled_backends=(BackendId.NATIVE_RUNTIME,),
                verification_state=VerificationState.LIVE_VERIFIED,
                backend_verification=(BackendVerification(
                    backend_id=BackendId.NATIVE_RUNTIME,
                    verification_state=VerificationState.LIVE_VERIFIED,
                ),),
            ))
        self.registry = ActionRegistry(tuple(specs))
        self.ambiguous = False

    def refresh_native_capabilities(self):
        pass

    def capabilities(self):
        return SimpleNamespace(model_dump=lambda **kw: {"tools": [
            {"action_type": kind, "application_id": "etc", "execution_ready": True,
             "allowed_actor_country_ids": [0, 1, 2],
             "parameters": [{"name": n} for n in model.model_fields]}
            for kind, model in (("declare_war", WarTarget), ("grant_diplomatic_dispute_cb", GrantTarget))
        ]})

    def execute(self, action):
        self.execute_calls += 1
        if self.ambiguous:
            raise TimeoutError("Response lost after dispatch")
        return FakeResult(status="confirmed_by_packet")


class Adapter:
    def __init__(self):
        self.pending = []
        self.acks = {}
        self.ack_transform = None
        self.fail_acks = set()

    async def pending_game_actions(self, country):
        return copy.deepcopy(self.pending)

    async def record_game_action_result(self, country, action_id, result):
        if action_id in self.fail_acks:
            raise RuntimeError(f"ack failed for {action_id}")
        acknowledged = {
            "id": action_id,
            "status": result.get("status"),
            "result": copy.deepcopy(result),
        }
        if self.ack_transform is not None:
            acknowledged = self.ack_transform(action_id, acknowledged)
        self.acks[action_id] = copy.deepcopy(acknowledged)
        return copy.deepcopy(acknowledged)


class Gate(FakeGate):
    denied = False

    def check(self, *args, **kwargs):
        if self.denied:
            raise PermissionError("multiplayer/unknown session")


class WarIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = PlatformStore(Path(self.temp.name) / "platform.db")
        self.async_runtime = AsyncRuntime()
        self.observations = FakeObservations(world(), revision=1)
        self.gate = Gate()
        self.broker = Broker()
        self.adapter = Adapter()
        self.allowed = True
        self.executor = PlatformExecutor(self.store, self.observations, self.gate, dict,
                                         lambda _: {"execution_authorized": True, "allowed_actions": ["*"]})
        self.patcher = patch.object(PlatformExecutor, "broker", new_callable=PropertyMock, return_value=self.broker)
        self.patcher.start()
        self.service = SimpleNamespace(
            session_id="s", store=self.store, observations=self.observations,
            async_runtime=self.async_runtime, gate=self.gate, executor=self.executor,
            require_scope=lambda s, c: None, empire_enabled=lambda c: True,
            diplomacy=lambda: self.adapter,
            autonomous_domain_allowed=lambda c, a: (self.allowed, "game action grant required"),
        )
        self.coordinator = DiplomacyWarCoordinator(self.service)

    def tearDown(self):
        self.patcher.stop()
        self.async_runtime.close()
        self.store.close()
        self.temp.cleanup()

    def observe(self, **kwargs):
        self.observations.snapshot = world(**kwargs)
        self.observations.revision += 1

    def test_full_ordered_flow_requires_both_exact_postconditions(self):
        self.adapter.pending = [intent(), intent("declare_war", action_id="war")]
        first = self.coordinator.tick(0)
        self.assertEqual([x["status"] for x in first], ["provisional_pending_save", "waiting_for_cb"])
        self.assertEqual(self.broker.execute_calls, 1)
        self.observe(cb=True, sha="b")
        second = self.coordinator.tick(0)
        self.assertEqual([x["status"] for x in second], ["confirmed_by_save", "provisional_pending_save"])
        self.assertEqual(self.broker.execute_calls, 2)
        # Submission itself, even a generic confirmed_by_packet receipt, is not a war.
        self.assertFalse(second[1]["verified"])
        self.observe(cb=True, war=True, sha="c")
        last = DiplomacyWarCoordinator(self.service).tick(0)
        self.assertTrue(last[1]["verified"])
        self.assertEqual(last[1]["evidence"]["observed"]["wars"][0]["war_id"], 7)
        self.assertEqual(self.broker.execute_calls, 2)

    def test_ambiguous_write_survives_restart_without_replay(self):
        self.broker.ambiguous = True
        self.adapter.pending = [intent()]
        self.assertEqual(self.coordinator.tick(0)[0]["status"], "uncertain")
        self.assertEqual(DiplomacyWarCoordinator(self.service).tick(0)[0]["status"], "uncertain")
        self.assertEqual(self.broker.execute_calls, 1)
        self.observe(cb=True, sha="b")
        self.assertTrue(self.coordinator.tick(0)[0]["verified"])

    def test_session_gate_and_permissions_apply_before_dispatch(self):
        self.adapter.pending = [intent()]
        self.gate.denied = True
        self.assertEqual(self.coordinator.tick(0)[0]["status"], "blocked")
        self.gate.denied = False
        self.allowed = False
        self.assertEqual(self.coordinator.tick(0)[0]["status"], "blocked")
        self.assertEqual(self.broker.execute_calls, 0)
        self.allowed = True
        self.coordinator.tick(0)
        self.assertEqual(self.broker.execute_calls, 1)

    def test_reload_does_not_replay_or_confirm_old_decision(self):
        self.adapter.pending = [intent()]
        self.gate.denied = True
        self.coordinator.tick(0)
        self.gate.denied = False
        self.observations.timeline += 1
        self.observe(cb=True, sha="b")
        self.assertIn("timeline", self.coordinator.tick(0)[0]["error"])
        self.assertEqual(self.broker.execute_calls, 0)

    def test_actor_session_and_immutable_source_are_checked(self):
        self.adapter.pending = [intent(actor="2")]
        self.assertEqual(self.coordinator.tick(0)[0]["status"], "rejected")
        self.adapter.pending = [dict(intent(), session_id="foreign")]
        self.assertEqual(self.coordinator.tick(0)[0]["status"], "rejected")
        self.adapter.pending = [intent()]
        self.coordinator.tick(0)
        self.adapter.pending = [intent(target="2")]
        self.assertEqual(self.coordinator.tick(0)[0]["status"], "rejected")
        self.assertEqual(self.broker.execute_calls, 1)

    def test_effective_date_and_cb_dependency(self):
        self.adapter.pending = [dict(intent(), effectiveAfter={"year": 2200, "month": 2, "day": 1})]
        self.assertEqual(self.coordinator.tick(0)[0]["status"], "scheduled")
        self.observations.game_date = "2200.02.01"
        self.assertEqual(self.coordinator.tick(0)[0]["status"], "provisional_pending_save")

    def test_wrong_target_or_goal_does_not_confirm_war(self):
        self.adapter.pending = [intent(), intent("declare_war", action_id="war")]
        self.coordinator.tick(0)
        self.observe(cb=True, sha="b")
        self.coordinator.tick(0)
        for target, goal in ((2, WAR_GOAL), (1, "wg_humiliation")):
            self.observe(cb=True, war=True, target=target, goal=goal, sha="c")
            self.assertFalse(self.coordinator.tick(0)[1]["verified"])

    def test_existing_cb_is_not_new_execution_evidence(self):
        before = war_state(world(cb=True), 0, 1)
        after = war_state(world(cb=True), 0, 1)
        self.assertIsNone(changed_postcondition(before, after, "grant_diplomatic_dispute_cb"))

    def test_native_rejection_is_not_left_pending_forever(self):
        self.adapter.pending = [intent()]
        self.coordinator.tick(0)
        self.broker.poll_result = FakeResult(status="rejected")
        self.assertEqual(self.coordinator.tick(0)[0]["status"], "rejected")
        self.assertEqual(self.broker.execute_calls, 1)

    def test_primary_participants_and_nested_goal_are_exact(self):
        self.assertEqual(len(war_state(world(war=True), 0, 1)["wars"]), 1)
        self.assertEqual(war_state(world(war=True, actor=1, target=0), 0, 1)["wars"], [])

    def test_malformed_envelope_is_durably_quarantined(self):
        self.adapter.pending = [intent(actor="2")]
        first = self.coordinator.tick(0)
        self.assertEqual(first[0]["status"], "rejected")
        self.assertTrue(first[0]["quarantined"])
        self.assertEqual(self.adapter.acks, {})
        self.assertEqual(self.broker.execute_calls, 0)

        restarted = DiplomacyWarCoordinator(self.service)
        second = restarted.tick(0)
        self.assertTrue(second[0]["quarantined"])
        self.assertEqual(self.adapter.acks, {})
        self.assertEqual(self.broker.execute_calls, 0)
        quarantined = self.store.items("diplomacy_game_action_quarantine/s")
        self.assertEqual(len(quarantined), 1)

    def test_ack_exception_is_isolated_per_action(self):
        self.adapter.pending = [
            intent(action_id="cb-a", target="1"),
            intent(action_id="cb-b", target="2"),
        ]
        self.adapter.fail_acks = {"cb-a"}
        result = self.coordinator.tick(0)
        self.assertEqual(self.broker.execute_calls, 2)
        self.assertEqual(set(self.adapter.acks), {"cb-b"})
        self.assertTrue(result[0]["ack_pending"])
        self.assertIn("ack failed", result[0]["ack_error"])
        self.assertEqual(result[1]["status"], "provisional_pending_save")
        row = self.store.get("diplomacy_game_actions/s", "cb-a")
        self.assertIn("ack failed", row["last_ack_error"]["message"])

    def test_terminal_cb_failure_rejects_dependent_declaration(self):
        self.adapter.pending = [intent(), intent("declare_war", action_id="war")]
        self.coordinator.tick(0)
        self.broker.poll_result = FakeResult(status="rejected")
        result = self.coordinator.tick(0)
        self.assertEqual([item["status"] for item in result], ["rejected", "rejected"])
        self.assertIn("ended as rejected", result[1]["error"])
        self.assertEqual(self.adapter.acks["war"]["status"], "rejected")
        self.assertEqual(self.broker.execute_calls, 1)

    def test_declaration_rechecks_current_cb_before_dispatch(self):
        self.adapter.pending = [intent()]
        self.coordinator.tick(0)
        self.observe(cb=True, sha="b")
        self.assertEqual(self.coordinator.tick(0)[0]["status"], "confirmed_by_save")

        self.adapter.pending = [intent("declare_war", action_id="war")]
        self.observe(cb=False, sha="c")
        result = self.coordinator.tick(0)
        self.assertEqual(result[0]["status"], "rejected")
        self.assertIn("no remaining lifetime", result[0]["error"])
        self.assertEqual(self.adapter.acks["war"]["status"], "rejected")
        self.assertEqual(self.broker.execute_calls, 1)

    def test_declaration_rejects_zero_days_left_cb(self):
        self.adapter.pending = [intent()]
        self.coordinator.tick(0)
        self.observe(cb=True, days_left="360", sha="b")
        self.assertEqual(self.coordinator.tick(0)[0]["status"], "confirmed_by_save")

        self.adapter.pending = [intent("declare_war", action_id="war")]
        self.observe(cb=True, days_left="0", sha="c")
        result = self.coordinator.tick(0)
        self.assertEqual(result[0]["status"], "rejected")
        self.assertIn("no remaining lifetime", result[0]["error"])
        self.assertEqual(self.broker.execute_calls, 1)

    def test_ack_downgrade_persists_and_suppresses_dependency(self):
        def downgrade(action_id, acknowledged):
            if action_id == "cb" and acknowledged["status"] == "confirmed_by_save":
                return {
                    "id": action_id,
                    "status": "provisional_pending_save",
                    "result": {
                        "status": "provisional_pending_save",
                        "verified": False,
                        "requested_status": "confirmed_by_save",
                        "confirmation_error": "duration evidence rejected",
                    },
                }
            return acknowledged

        self.adapter.ack_transform = downgrade
        self.adapter.pending = [intent()]
        self.coordinator.tick(0)
        self.observe(cb=True, sha="b")
        result = self.coordinator.tick(0)
        self.assertEqual(result[0]["status"], "ack_conflict")
        row = self.store.get("diplomacy_game_actions/s", "cb")
        self.assertIn("ack_conflict", row)
        self.assertEqual(
            row["ack_conflict"]["reason"], "duration evidence rejected"
        )

        self.adapter.pending = [intent(), intent("declare_war", action_id="war")]
        restarted = DiplomacyWarCoordinator(self.service)
        result = restarted.tick(0)
        self.assertEqual([item["status"] for item in result], [
            "ack_conflict", "rejected",
        ])
        self.assertIn("acknowledgement conflict", result[1]["error"])
        self.assertEqual(self.adapter.acks["war"]["status"], "rejected")
        self.assertEqual(self.broker.execute_calls, 1)


if __name__ == "__main__":
    unittest.main()
