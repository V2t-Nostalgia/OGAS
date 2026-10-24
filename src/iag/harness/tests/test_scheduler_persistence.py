from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from typing import Any

from iag.harness import (
    AgentHarness,
    AgentRole,
    GameDate,
    HarnessAction,
    HarnessEvent,
    PlanBook,
    PlanTask,
    StructuredPlan,
    SubmissionReceipt,
)
from iag.harness.storage import HarnessStore
from iag.harness.tests._fixtures import full_config, observation


def plan_with_tasks(*tasks: PlanTask, role: AgentRole = AgentRole.ECONOMY) -> StructuredPlan:
    return StructuredPlan(
        plan_id="plan-1",
        title="Test plan",
        objective="Exercise the durable scheduler",
        role=role,
        tasks=list(tasks),
    )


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


class SchedulerPersistenceTests(unittest.TestCase):
    def test_denied_native_task_does_not_starve_later_diplomacy_task(self) -> None:
        seen: list[Any] = []

        def gate(_session: str, _country: str, task: dict[str, Any]) -> bool:
            return task["role"] != "economy"

        with tempfile.TemporaryDirectory() as temporary:
            harness = AgentHarness(
                Path(temporary) / "harness.sqlite3",
                dispatch_allowed=gate,
                submit_callback=lambda request: (
                    seen.append(request) or SubmissionReceipt(accepted=True)
                ),
            )
            native = plan_with_tasks(
                PlanTask(
                    node_id="native-write",
                    title="Native write",
                    objective="Must wait for SP",
                    due="immediate",
                    action=HarnessAction(
                        action_type="build_building",
                        target_id="planet-1",
                        arguments={},
                        priority=99,
                    ),
                ),
                role=AgentRole.ECONOMY,
            ).model_copy(update={"plan_id": "economy-plan"})
            diplomacy = plan_with_tasks(
                PlanTask(
                    node_id="diplomacy-write",
                    title="Diplomacy write",
                    objective="Continue formal diplomacy",
                    due="immediate",
                    action=HarnessAction(
                        action_type="respond_diplomatic_action",
                        target_id="other-country",
                        arguments={},
                        priority=10,
                    ),
                ),
                role=AgentRole.DIPLOMACY,
            ).model_copy(update={"plan_id": "diplomacy-plan"})
            harness.plan_book.persist(
                "s",
                "c",
                native,
                current_date=GameDate.parse("2200.01.01"),
            )
            harness.plan_book.persist(
                "s",
                "c",
                diplomacy,
                current_date=GameDate.parse("2200.01.01"),
            )
            result = harness.tick("s", "c", observation(), run_models=False)
            self.assertEqual([item.action_type for item in seen], ["respond_diplomatic_action"])
            self.assertEqual(len(result.deferred), 1)
            self.assertEqual(result.deferred[0]["node_id"], "native-write")
            states = {
                item["node_id"]: item["state"]
                for item in harness.inspect_empire("s", "c")["schedule"]
            }
            self.assertEqual(states["native-write"], "planned")
            self.assertEqual(states["diplomacy-write"], "accepted")
            self.assertIsNotNone(harness.inspect_empire("s", "c")["baseline"])

    def test_game_date_tick_dispatches_after_restart_without_new_observation(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "harness.sqlite3"
            PlanBook(HarnessStore(path)).persist(
                "s",
                "c",
                plan_with_tasks(task("resume")),
                current_date=GameDate.parse("2200.01.01"),
            )
            seen: list[Any] = []
            harness = AgentHarness(
                path,
                submit_callback=lambda request: (
                    seen.append(request) or SubmissionReceipt(accepted=True)
                ),
            )
            result = harness.tick_game_date(
                "s",
                "c",
                "2200.01.02",
                run_models=False,
            )
            self.assertEqual(len(seen), 1)
            self.assertEqual(result.submitted[0]["state"], "accepted")

    def test_dispatch_gate_denial_leaves_task_planned_and_resumes(self) -> None:
        allowed = {"value": False}
        seen: list[Any] = []
        with tempfile.TemporaryDirectory() as temporary:
            harness = AgentHarness(
                Path(temporary) / "harness.sqlite3",
                dispatch_allowed=lambda _session, _country, _task: allowed["value"],
                submit_callback=lambda request: (
                    seen.append(request) or SubmissionReceipt(accepted=True)
                ),
            )
            harness.plan_book.persist(
                "s",
                "c",
                plan_with_tasks(task("gated")),
                current_date=GameDate.parse("2200.01.01"),
            )
            first = harness.tick("s", "c", observation(), run_models=False)
            self.assertEqual(seen, [])
            self.assertEqual(first.deferred[0]["reason"], "dispatch_gate_denied")
            self.assertEqual(
                harness.inspect_empire("s", "c")["schedule"][0]["state"],
                "planned",
            )
            allowed["value"] = True
            second = harness.tick("s", "c", observation(), run_models=False)
            self.assertEqual(len(seen), 1)
            self.assertEqual(second.submitted[0]["state"], "accepted")

    def test_session_write_denial_race_releases_claim_for_retry(self) -> None:
        class SessionWriteDenied(RuntimeError):
            pass

        attempts = {"value": 0}

        def submit(_request: Any) -> SubmissionReceipt:
            attempts["value"] += 1
            if attempts["value"] == 1:
                raise SessionWriteDenied("SP session required")
            return SubmissionReceipt(accepted=True)

        with tempfile.TemporaryDirectory() as temporary:
            harness = AgentHarness(
                Path(temporary) / "harness.sqlite3",
                submit_callback=submit,
            )
            harness.plan_book.persist(
                "s",
                "c",
                plan_with_tasks(task("denied")),
                current_date=GameDate.parse("2200.01.01"),
            )
            first = harness.tick("s", "c", observation(), run_models=False)
            self.assertEqual(first.deferred[0]["reason"], "session_write_denied")
            inspected = harness.inspect_empire("s", "c")
            self.assertEqual(inspected["schedule"][0]["state"], "planned")
            self.assertEqual(inspected["corrections"], [])
            second = harness.tick("s", "c", observation(), run_models=False)
            self.assertEqual(attempts["value"], 2)
            self.assertEqual(second.submitted[0]["state"], "accepted")
            self.assertEqual(len(harness.inspect_empire("s", "c")["intents"]), 1)

    def test_compiled_application_resolver_owns_general_action(self) -> None:
        seen: list[Any] = []
        with tempfile.TemporaryDirectory() as temporary:
            harness = AgentHarness(
                Path(temporary) / "harness.sqlite3",
                application_resolver=lambda _s, _c, action, _role, _args: (
                    "fleet_operations" if action == "new_command" else None
                ),
                submit_callback=lambda request: (
                    seen.append(request) or SubmissionReceipt(accepted=True)
                ),
            )
            plan = plan_with_tasks(
                PlanTask(
                    node_id="general",
                    title="General action",
                    objective="Use compiled owner",
                    due="immediate",
                    action=HarnessAction(
                        action_type="new_command",
                        target_id="target",
                        arguments={},
                    ),
                )
            )
            harness.plan_book.persist(
                "s",
                "c",
                plan,
                current_date=GameDate.parse("2200.01.01"),
            )
            harness.tick("s", "c", observation(), run_models=False)
            self.assertEqual(seen[0].application_id, "fleet_operations")

    def test_pending_correction_is_sent_to_the_next_department_plan(self) -> None:
        prompts: list[str] = []

        def completion(
            endpoint: Any,
            messages: list[dict[str, Any]],
            **_kwargs: Any,
        ) -> dict[str, Any]:
            text = "\n".join(str(item.get("content", "")) for item in messages)
            prompts.append(text)
            if endpoint.model_id == "model-supreme":
                return {
                    "content": '{"strategy_summary":"Lead","objectives":[],"department_requests":{},"event_chain_direction":""}'
                }
            if endpoint.model_id == "model-diplomacy":
                return {
                    "content": '{"domain":"diplomacy","brief":"Talk","priorities":[],"constraints":[]}'
                }
            if endpoint.model_id.startswith("model-expert-"):
                return {
                    "content": '{"expert_id":"x","assessment":"x","objectives":[],"actions":[],"reasoning_summary":"x"}'
                }
            return {
                "content": '{"title":"Plan","objective":"Plan","strategy_summary":"Plan","tasks":[{"node_id":"n","title":"n","objective":"n","action":{"action_type":"build_building","target_id":"p","arguments":{},"priority":50},"due":"immediate","depends_on":[]}]}'
            }

        with tempfile.TemporaryDirectory() as temporary:
            harness = AgentHarness(
                Path(temporary) / "harness.sqlite3",
                full_config(),
                completion_fn=completion,
                submit_callback=lambda _request: SubmissionReceipt(accepted=True),
            )
            harness.register_empire("s", "c")
            harness.store.add_correction(
                "s",
                "c",
                AgentRole.ECONOMY,
                "old-plan",
                "old-node",
                observed="accepted_but_postcondition_failed",
                expected="build_building",
                evidence={"unique-correction-marker": True},
            )
            result = harness.tick("s", "c", observation())
            self.assertIn(AgentRole.ECONOMY, result.planned_roles)
            self.assertTrue(
                any("unique-correction-marker" in item for item in prompts)
            )
            self.assertEqual(
                harness.inspect_empire("s", "c")["corrections"][0]["status"],
                "consumed",
            )

    def test_unchanged_observation_dispatches_with_models_disabled(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            seen: list[Any] = []
            harness = AgentHarness(
                Path(temporary) / "harness.sqlite3",
                submit_callback=lambda request: (
                    seen.append(request) or SubmissionReceipt(accepted=True)
                ),
            )
            harness.register_empire("s", "c")
            obs = observation()
            harness.tick("s", "c", obs, run_models=False)
            harness.tick("s", "c", obs, run_models=False)
            PlanBook(harness.store).persist("s", "c", plan_with_tasks(task("one")), current_date=GameDate.parse("2200.01.01"))
            result = harness.tick("s", "c", obs, run_models=False)
            self.assertEqual(result.model_calls, 0)
            self.assertEqual(len(seen), 1)
            self.assertEqual(seen[0].application_id, "economy_governance")

    def test_accepted_chain_progresses_while_verification_is_pending(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            seen: list[Any] = []

            def verify(_request: Any, _receipt: Any) -> None:
                return None

            harness = AgentHarness(
                Path(temporary) / "harness.sqlite3",
                verify_callback=verify,
                submit_callback=lambda request: (
                    seen.append(request) or SubmissionReceipt(accepted=True)
                ),
            )
            harness.register_empire("s", "c")
            PlanBook(harness.store).persist(
                "s",
                "c",
                plan_with_tasks(task("one"), task("two", ["one"])),
                current_date=GameDate.parse("2200.01.01"),
            )
            result = harness.tick("s", "c", observation(), run_models=False)
            self.assertEqual(len(seen), 2)
            self.assertEqual(len(result.corrections), 0)
            self.assertEqual(harness.inspect_empire("s", "c")["corrections"], [])
            states = {
                item["node_id"]: item["state"]
                for item in harness.inspect_empire("s", "c")["schedule"]
            }
            self.assertEqual(states, {"one": "accepted", "two": "accepted"})

    def test_explicit_verification_failure_creates_async_correction(self) -> None:
        state = {"value": "pending"}
        with tempfile.TemporaryDirectory() as temporary:
            harness = AgentHarness(
                Path(temporary) / "harness.sqlite3",
                verify_callback=lambda _request, _receipt: {"state": state["value"]},
                submit_callback=lambda _request: SubmissionReceipt(accepted=True),
            )
            PlanBook(harness.store).persist(
                "s",
                "c",
                plan_with_tasks(task("one")),
                current_date=GameDate.parse("2200.01.01"),
            )
            harness.tick("s", "c", observation(), run_models=False)
            self.assertEqual(harness.inspect_empire("s", "c")["corrections"], [])
            state["value"] = "failed"
            result = harness.tick("s", "c", observation(), run_models=False)
            self.assertEqual(len(result.corrections), 1)
            corrections = harness.inspect_empire("s", "c")["corrections"]
            self.assertEqual(corrections[0]["observed"], "accepted_but_postcondition_failed")

    def test_crash_recovery_marks_claim_uncertain_without_resubmission(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "harness.sqlite3"
            store = HarnessStore(path)
            PlanBook(store).persist(
                "s",
                "c",
                plan_with_tasks(task("one")),
                current_date=GameDate.parse("2200.01.01"),
            )
            claimed = store.claim_next_task(
                "s",
                "c",
                GameDate.parse("2200.01.01"),
            )
            self.assertIsNotNone(claimed)
            callbacks: list[Any] = []
            harness = AgentHarness(
                path,
                submit_callback=lambda request: (
                    callbacks.append(request) or SubmissionReceipt(accepted=True)
                ),
            )
            result = harness.tick("s", "c", observation(), run_models=False)
            self.assertEqual(callbacks, [])
            self.assertEqual(result.model_calls, 0)
            inspected = harness.inspect_empire("s", "c")
            self.assertEqual(inspected["schedule"][0]["state"], "uncertain")
            self.assertEqual(inspected["intents"][0]["state"], "uncertain")
            self.assertEqual(len(inspected["corrections"]), 1)

    def test_cadence_and_event_chain_wake_leader_once(self) -> None:
        completion_calls: list[str] = []

        def completion(endpoint: Any, _messages: list[dict[str, Any]], **_kwargs: Any) -> dict[str, Any]:
            completion_calls.append(endpoint.model_id)
            if endpoint.model_id == "model-supreme":
                return {
                    "content": '{"strategy_summary":"Long strategy","objectives":[],"department_requests":{},"event_chain_direction":""}'
                }
            if endpoint.model_id == "model-diplomacy":
                return {
                    "content": '{"domain":"diplomacy","brief":"Annual diplomacy","priorities":[],"constraints":[]}'
                }
            if endpoint.model_id.startswith("model-expert-"):
                return {
                    "content": '{"expert_id":"x","assessment":"x","objectives":[],"actions":[],"reasoning_summary":"x"}'
                }
            return {
                "content": '{"title":"Diplomacy","objective":"Talk","strategy_summary":"Talk","tasks":[{"node_id":"talk","title":"Talk","objective":"Talk","action":{"action_type":"respond_diplomatic_action","target_id":"other","arguments":{},"priority":50},"due":"immediate","depends_on":[]}]}'
            }

        with tempfile.TemporaryDirectory() as temporary:
            harness = AgentHarness(
                Path(temporary) / "harness.sqlite3",
                full_config(leader_review_interval_years=4),
                completion_fn=completion,
                submit_callback=lambda _request: SubmissionReceipt(accepted=True),
            )
            harness.register_empire("s", "c")
            initial = harness.tick("s", "c", observation())
            self.assertIn(AgentRole.SUPREME, initial.planned_roles)
            cadence = harness.inspect_empire("s", "c")["cadence"]
            self.assertEqual(cadence["leader_next"], "2204.01.01")
            self.assertEqual(cadence["diplomacy_next"], "2201.01.01")

            first = harness.handle_event(
                "s",
                "c",
                HarnessEvent(
                    event_id="war-1",
                    event_chain_id="war-chain",
                    kind="war_declared",
                    severity="critical",
                    requires_leader=True,
                ),
                observation(game_date="2200.02.01", revision=2),
            )
            second = harness.handle_event(
                "s",
                "c",
                HarnessEvent(
                    event_id="war-2",
                    event_chain_id="war-chain",
                    kind="capital_attacked",
                    severity="critical",
                    requires_leader=True,
                ),
                observation(game_date="2200.02.02", revision=3),
            )
            self.assertIn(AgentRole.SUPREME, first.planned_roles)
            self.assertNotIn(AgentRole.SUPREME, second.planned_roles)


if __name__ == "__main__":
    unittest.main()
