"""Integration regressions for PlatformService, backend routes, and AgentHarness."""

from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from iag.harness.contracts import AgentRole
from iag.platform.modules import ModuleManager
from iag.platform.service import PlatformService, _CountryScopedRuleService
from iag.platform.session_policy import (
    SessionEvidence,
    SessionEvidenceKind,
    SessionMode,
)
from iag.platform.store import PlatformStore
from iag.platform.tests._guard_fixture import install_guard_provider
from iag.rules.candidates import RuleCandidateRequest, validate_native_candidate
from iag.rules.constraints import Truth


class NativeSessionStatus(SimpleNamespace):
    """Application-boundary fixture, not a mainline native protocol type."""


class NativeCompiledActionValidation(SimpleNamespace):
    """Read-only validator fixture for the application rule adapter."""

    def __init__(self, **values):
        super().__init__(**{
            "detail": "", "target_authority_verified": False,
            "actor_authority_verified": False, **values,
        })


class HarnessCompositionReviewTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.service = PlatformService(Path(self.temporary.name) / "data")
        self.service.register_empire({"country_id": 0, "name": "First"})
        self.service.register_empire({"country_id": 1, "name": "Second"})

    def tearDown(self) -> None:
        self.service._diplomacy = None
        self.service.close()
        self.temporary.cleanup()

    def allow_native_guard(self):
        install_guard_provider(self.service)
        self.service.gate.observe_native_guard({
            "schema": "ogas.multiplayer_guard.v1", "process_id": 12345,
            "process_start_ticks": "12345", "installed": True,
            "sticky_locked": False, "write_allowed": True, "reason": "fixture_single_player",
        })
        self.service.gate.observe(SessionEvidence(
            self.service.gate.epoch, SessionMode.SINGLE_PLAYER,
            SessionEvidenceKind.NATIVE_SESSION_STATE, "fixture", "fixture", (0, 1),
        ))

    def test_failed_diplomacy_configuration_closes_started_transport(self) -> None:
        self.service.modules.loaded["galaxy_meeting"] = object()
        self.service.store.put(
            "settings",
            "global",
            {
                "session_id": "default",
                "diplomacy": {
                    "start_date": "2200.01.01",
                    "countries": [{"country_id": "0"}],
                },
            },
        )
        adapter = SimpleNamespace(
            start=AsyncMock(), configure_session=AsyncMock(), close=AsyncMock()
        )
        with (
            patch("iag.diplomacy.DiplomacyAdapter", return_value=adapter),
            self.assertRaises(ValueError),
        ):
            self.service.diplomacy()
        adapter.start.assert_awaited_once()
        adapter.configure_session.assert_not_awaited()
        adapter.close.assert_awaited_once()
        self.assertIsNone(self.service._diplomacy)

    def test_model_roles_and_prompts_are_empire_scoped(self) -> None:
        self.service.save_empire_config(
            0,
            {
                "roles": {
                    "economy": {
                        "model": {
                            "model": "fixture-economy",
                            "base_url": "http://127.0.0.1:1",
                        },
                        "system_prompt": "FIRST EMPIRE ONLY",
                    }
                },
                "experts": [
                    {
                        "expert_id": f"expert-{index}",
                        "model": {
                            "model": f"fixture-expert-{index}",
                            "base_url": "http://127.0.0.1:1",
                        },
                        "system_prompt": f"EXPERT PROMPT {index}",
                        "request_options": {"temperature": 0.1 + index / 10},
                    }
                    for index in range(3)
                ],
            },
        )
        first = self.service._harness_config(0)
        second = self.service._harness_config(1)
        self.assertIsNotNone(first.economy)
        self.assertEqual(first.economy.system_prompt, "FIRST EMPIRE ONLY")
        self.assertIsNone(second.economy)
        self.assertEqual(
            [expert.expert_id for expert in first.experts],
            ["expert-0", "expert-1", "expert-2"],
        )
        self.assertEqual(
            [expert.system_prompt for expert in first.experts],
            ["EXPERT PROMPT 0", "EXPERT PROMPT 1", "EXPERT PROMPT 2"],
        )
        for index, expert in enumerate(first.experts):
            self.assertAlmostEqual(
                expert.request_options["temperature"], 0.1 + index / 10
            )

    def test_dynamic_owner_preflight_uses_scope_and_compiled_capability(self) -> None:
        capability = {
            "tools": [
                {
                    "application_id": "economy_governance",
                    "action_type": "dynamic_command",
                    "action_version": 1,
                }
            ]
        }
        authority = SimpleNamespace(
            execution_authorized=True,
            granted_action_types=frozenset({"dynamic_command"}),
        )
        gate = self.service.gate
        gate.observe_native_guard(install_guard_provider(self.service)["multiplayer_guard"])
        gate.observe(
            SessionEvidence(
                epoch=gate.epoch,
                mode=SessionMode.SINGLE_PLAYER,
                kind=SessionEvidenceKind.NATIVE_SESSION_STATE,
                source="stellaris_runtime",
                reason="composition fixture",
                authorized_country_ids=(0,),
            )
        )
        task = {
            "role": "economy",
            "application_id": "economy_governance",
            "action": {"action_type": "dynamic_command", "arguments": {}},
        }
        with (
            patch.object(
                self.service.executor,
                "capabilities",
                return_value=capability,
            ),
            patch.object(
                self.service.executor,
                "authority",
                return_value=authority,
            ),
        ):
            self.assertEqual(
                self.service.resolve_application(
                    "default",
                    "0",
                    "dynamic_command",
                    AgentRole.ECONOMY,
                    {},
                ),
                "economy_governance",
            )
            self.assertTrue(
                self.service.dispatch_allowed("default", "0", task)["allowed"]
            )
            denied = self.service.dispatch_allowed("default", "1", task)
            self.assertFalse(denied["allowed"])

    def test_unchanged_save_dispatches_scheduler_with_models_disabled(self) -> None:
        self.allow_native_guard()
        self.service.store.put(
            "settings",
            "global",
            {"session_id": "default", "autonomy_enabled": False},
        )
        with (
            patch.object(self.service.observations, "update", return_value=False),
            patch.object(
                self.service,
                "session_producer",
                return_value=SimpleNamespace(poll=lambda _payload: None),
            ),
            patch.object(self.service, "empire_enabled", return_value=True),
            patch.object(
                self.service,
                "queue_job",
                return_value={"state": "queued"},
            ) as queue_job,
        ):
            self.service.tick(run_models=False)
        queue_job.assert_called()

    def test_domain_bridge_writes_require_explicit_autonomous_grant(self) -> None:
        decisions = []
        for action_type in ("military_create_operation", "diplomacy_action"):
            decisions.append(
                self.service.dispatch_allowed(
                    "default",
                    "0",
                    {
                        "role": "diplomacy",
                        "action": {"action_type": action_type, "arguments": {}},
                    },
                )
            )
        # No execution grant and no live single-player evidence are configured.
        self.assertTrue(all(item["allowed"] is False for item in decisions))
        self.service.save_empire_config(
            0,
            {
                "execution_authorized": True,
                "allowed_actions": ["military_create_operation", "diplomacy_action"],
            },
        )
        decisions = [
            self.service.dispatch_allowed(
                "default",
                "0",
                {
                    "role": "diplomacy",
                    "action": {"action_type": action_type, "arguments": {}},
                },
            )
            for action_type in ("military_create_operation", "diplomacy_action")
        ]
        # Empire grants cannot bypass the process-wide single-player guard.
        self.assertTrue(all(not item["allowed"] for item in decisions))
        self.allow_native_guard()
        self.assertTrue(all(self.service.dispatch_allowed("default", "0", {
            "action": {"action_type": action, "arguments": {}},
        })["allowed"] for action in ("military_create_operation", "diplomacy_action")))

    def test_domain_error_is_not_reported_as_verified(self) -> None:
        self.allow_native_guard()
        from iag.diplomacy.adapter import DiplomacyAdapter
        self.service._diplomacy = DiplomacyAdapter(self.service.data_dir / "test-diplomacy.sqlite", transport_mode="memory")
        self.service.save_empire_config(
            0,
            {
                "execution_authorized": True,
                "allowed_actions": ["diplomacy_action"],
            },
        )
        with patch.object(
            self.service._diplomacy, "prepare_action", return_value={"recipients": ["1"], "content": "test"}
        ), patch.object(
            self.service,
            "diplomacy_action",
            return_value={"ok": False, "error": "domain rejected action"},
        ):
            receipt = self.service.submit(
                {
                    "session_id": "default",
                    "country_id": "0",
                    "application_id": "etc",
                    "role": "diplomacy",
                    "plan_id": "plan",
                    "node_id": "node",
                    "intent_id": uuid.uuid4().hex,
                    "idempotency_key": uuid.uuid4().hex,
                    "action_type": "diplomacy_action",
                    "target_id": "",
                    "arguments": {"action": "mail_send", "payload": {"recipients": ["1"], "content": "test"}},
                    "priority": 50,
                }
            )
        self.assertFalse(receipt["accepted"])
        self.assertFalse(receipt["verified"])

    def test_failed_diplomacy_plan_is_explicitly_held_without_direct_execution(self) -> None:
        self.allow_native_guard()
        finished: list[tuple[str, str, list[dict]]] = []

        class FakeDiplomacy:
            async def political_context(self, country_id):
                return {"commitments": [], "mail": []}

            async def model_invocations(self, country_id):
                self.country_id = country_id
                return [
                    {
                        "trigger_id": "invalid-trigger",
                        "kind": "formal_meeting",
                        "context": {},
                    }
                ]

            async def finish_trigger(self, trigger_id, country_id, actions):
                finished.append((trigger_id, str(country_id), actions))
                return {"ok": True}

        self.service.save_empire_config(
            0,
            {
                "execution_authorized": True,
                "allowed_actions": ["diplomacy_action"],
            },
        )
        self.service._diplomacy = FakeDiplomacy()
        harness = SimpleNamespace(
            configure_empire=lambda *_args, **_kwargs: None,
            run_diplomacy_trigger=lambda *_args, **_kwargs: {
                "ok": False, "retryable": False,
                "error": "department_planner: invalid plan after bounded corrections",
            }
        )
        result = self.service._run_diplomacy_triggers(0, harness, {})
        self.assertEqual(
            result[0]["error"], "department_planner: invalid plan after bounded corrections"
        )
        self.assertEqual(result[0]["status"], "held")
        self.assertEqual(finished, [])
        rows = self.service.store.db.execute(
            "SELECT payload FROM events WHERE session_id=? AND country_id=? AND kind=?",
            ("default", 0, "diplomacy_trigger_planning_hold"),
        ).fetchall()
        self.assertTrue(rows)
        self.assertIn("invalid plan after bounded corrections", rows[-1]["payload"])

    def test_manual_chat_does_not_finish_unrelated_diplomacy_triggers(self) -> None:
        self.allow_native_guard()
        finished: list[str] = []

        class FakeDiplomacy:
            async def model_invocations(self, _country_id):
                return [
                    {
                        "trigger_id": "pending-diplomacy",
                        "kind": "formal_meeting",
                        "context": {},
                    }
                ]

            async def finish_trigger(self, trigger_id, _country_id, _actions):
                finished.append(trigger_id)
                return {"ok": True}

        class FakeHarness:
            def configure_empire(self, *_args, **_kwargs):
                return {}

            def tick(self, *_args, **_kwargs):
                return {
                    "session_id": "default",
                    "country_id": "0",
                    "game_date": "2200.01.01",
                    "role_responses": [
                        {"role": "economy", "message": "Economy response"}
                    ],
                }

            def run_diplomacy_trigger(self, *_args, **_kwargs):
                return {"ok": True, "response": {"actions": []}}

        self.service.save_empire_config(
            0,
            {
                "execution_authorized": True,
                "allowed_actions": ["diplomacy_action"],
            },
        )
        self.service._diplomacy = FakeDiplomacy()
        observation = {
            "session_id": "default",
            "country_id": 0,
            "game_date": "2200.01.01",
            "snapshot_id": "a" * 64,
            "revision": 1,
            "timeline": 0,
            "domains": {},
            "errors": {},
        }
        with (
            patch.object(self.service, "empire_enabled", return_value=True),
            patch.object(self.service, "visible", return_value=observation),
            patch.object(self.service, "political_context", return_value={}),
            patch.object(self.service, "harness", return_value=FakeHarness()),
        ):
            queued = self.service.chat(
                0,
                {"role": "economy", "message": "Review the budget only."},
            )
            job_id = queued["job"]["job_id"]
            deadline = time.monotonic() + 3
            while (
                self.service.jobs[job_id]["state"] in {"queued", "running"}
                and time.monotonic() < deadline
            ):
                time.sleep(0.01)
        self.assertEqual(finished, [])
        messages = self.service.store.messages(self.service.session_id, 0, "economy")
        self.assertEqual(messages[-1]["text"], "Economy response")

    def test_session_switch_hides_old_process_jobs(self) -> None:
        queued = self.service.queue_job(
            "fixture",
            0,
            lambda: {"private": "old session result"},
        )
        job_id = queued["job_id"]
        deadline = time.monotonic() + 3
        while (
            self.service.jobs[job_id]["state"] in {"queued", "running"}
            and time.monotonic() < deadline
        ):
            time.sleep(0.01)
        self.service.save_settings({"session_id": "new-session"})
        self.assertEqual(self.service.status()["jobs"], [])

    def test_backend_rejects_job_from_another_session(self) -> None:
        from apps.platform_backend.__main__ import make_server

        self.service.jobs["foreign"] = {
            "job_id": "foreign",
            "session_id": "other-session",
            "state": "completed",
        }
        server, token = make_server(self.service)
        thread = __import__("threading").Thread(
            target=server.serve_forever, daemon=True
        )
        thread.start()
        try:
            request = urllib.request.Request(
                f"http://127.0.0.1:{server.server_port}/api/platform/jobs/foreign",
                headers={"Authorization": "Bearer " + token},
            )
            with self.assertRaises(urllib.error.HTTPError) as raised:
                urllib.request.urlopen(request)
            self.assertEqual(raised.exception.code, 400)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(2)

    def test_human_diplomacy_is_denied_in_multiplayer(self) -> None:
        native = install_guard_provider(self.service)
        native["multiplayer_guard"].update(process_start_ticks="456790",
                                           sticky_locked=True, write_allowed=False)
        class FakeDiplomacy:
            async def desktop_post(self, country_id, payload):
                return {
                    "ok": True,
                    "country_id": country_id,
                    "action": payload["action"],
                }

        gate = self.service.gate
        gate.observe(
            SessionEvidence(
                epoch=gate.epoch,
                mode=SessionMode.MULTIPLAYER,
                kind=SessionEvidenceKind.REMOTE_PEER,
                source="fixture",
                reason="multiplayer session",
                authorized_country_ids=(0,),
            )
        )
        with patch.object(self.service, "diplomacy", return_value=FakeDiplomacy()) as adapter:
            with self.assertRaisesRegex(RuntimeError, "multiplayer_autonomy_unavailable"):
                self.service.diplomacy_action(0, {"action": "notify"})
            adapter.assert_not_called()
        self.assertFalse(gate.status().write_allowed)

    def test_formal_response_uses_current_clock_before_delivery(self) -> None:
        self.allow_native_guard()
        class Adapter:
            date = "2200.01.01"
            fail = False
            sends = 0

            async def update_game_date(self, value):
                if self.fail:
                    raise RuntimeError("clock disconnected")
                self.date = value

            async def desktop_post(self, country_id, payload):
                self.sends += 1
                return {"date_at_delivery": self.date}

            async def close(self):
                return None

        self.service.save_settings({"diplomacy": {}})
        adapter = Adapter()
        self.service._diplomacy = adapter
        self.service.observations.game_date = "2200.02.02"
        payload = {"action": "mail_send", "msg_type": "response"}
        with patch.object(self.service, "_run_diplomacy_game_actions", return_value=[]):
            result = self.service.diplomacy_action(0, payload)
            self.assertEqual(result["date_at_delivery"], "2200.02.02")
            adapter.fail = True
            with self.assertRaisesRegex(RuntimeError, "Synchronize"):
                self.service.diplomacy_action(0, payload)
            self.assertEqual(adapter.sends, 1)

    def test_diplomacy_game_actions_require_enabled_and_synced_clock(self) -> None:
        self.allow_native_guard()
        class SyncAdapter:
            def __init__(self, *, fail: bool = False):
                self.fail = fail
                self.dates = []

            async def update_game_date(self, game_date):
                if self.fail:
                    raise RuntimeError("date sync failed")
                self.dates.append(game_date)
                return {"game_date": game_date}

            async def close(self):
                return None

        self.service.observations.game_date = "2200.01.01"
        self.service.save_settings({"diplomacy": {}})
        self.service._diplomacy = SyncAdapter()
        with patch.object(self.service.diplomacy_war, "tick", return_value=[]) as tick:
            self.assertEqual(
                self.service._run_diplomacy_game_actions(0, date_synced=False), []
            )
            tick.assert_not_called()

            self.service.save_settings({"diplomacy": False})
            self.assertEqual(
                self.service._run_diplomacy_game_actions(0, date_synced=True), []
            )
            tick.assert_not_called()

            self.service.save_settings(
                {"diplomacy": {}}
            )
            self.service._diplomacy = SyncAdapter()
            self.assertTrue(self.service._sync_diplomacy_date())
            self.service._run_diplomacy_game_actions(0, date_synced=True)
            tick.assert_called_once_with(0)

            self.service._diplomacy = SyncAdapter(fail=True)
            self.assertFalse(self.service._sync_diplomacy_date())
            self.assertIn("date sync failed", self.service.errors["diplomacy"])
            self.service._run_diplomacy_game_actions(0, date_synced=False)
            tick.assert_called_once_with(0)

    def test_reload_increments_observation_epoch_and_queues_no_model_tick(self) -> None:
        with patch.object(
            self.service,
            "queue_job",
            return_value={"job_id": "reload-job", "state": "queued"},
        ) as queue:
            result = self.service.reload_observation()
        self.assertEqual(result["observation_epoch"], 1)
        self.assertEqual(self.service.settings()["observation_epoch"], 1)
        self.assertIsNone(self.service.observations.source_signature)
        self.assertFalse(self.service.gate.status().write_allowed)
        queue.assert_called_once()
        self.assertEqual(queue.call_args.args[0], "reload_observation")

    def test_backend_reload_route_uses_explicit_observation_epoch(self) -> None:
        from apps.platform_backend.__main__ import make_server

        server, token = make_server(self.service)
        thread = __import__("threading").Thread(
            target=server.serve_forever, daemon=True
        )
        thread.start()
        try:
            request = urllib.request.Request(
                f"http://127.0.0.1:{server.server_port}/api/platform/reload",
                data=b"{}",
                headers={
                    "Authorization": "Bearer " + token,
                    "Content-Type": "application/json",
                },
            )
            with (
                patch.object(
                    self.service,
                    "queue_job",
                    return_value={"job_id": "reload-job", "state": "queued"},
                ),
                urllib.request.urlopen(request) as response,
            ):
                value = json.load(response)
            self.assertEqual(value["observation_epoch"], 1)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(2)

    def test_release_control_accepts_group_id_without_operation_id(self) -> None:
        self.allow_native_guard()
        calls = []
        fake = SimpleNamespace(
            release=lambda *args, **kwargs: calls.append((args, kwargs)) or {"ok": True}
        )
        with patch.object(self.service, "military", return_value=fake):
            result = self.service.military_action(
                0, {"operation": "release_control", "group_id": "group-1"}
            )
        self.assertTrue(result["ok"])
        self.assertIsNone(calls[0][0][2])
        self.assertEqual(calls[0][1]["group_id"], "group-1")

    def test_disabled_empire_military_routes_are_rejected(self) -> None:
        self.allow_native_guard()
        with patch.object(self.service, "empire_enabled", return_value=False):
            with self.assertRaises(PermissionError):
                self.service.military_status(0)
            with self.assertRaises(PermissionError):
                self.service.military_action(0, {"operation": "create_group"})

    def test_autonomous_military_creation_is_local_planning_only(self) -> None:
        self.allow_native_guard()
        calls = []
        fake = SimpleNamespace(
            create=lambda *args, **kwargs: calls.append((args, kwargs)) or {"ok": True}
        )
        with (
            patch.object(self.service, "military", return_value=fake),
            patch.object(self.service, "visible", return_value={}),
            patch.object(
                self.service, "military_authority", return_value=SimpleNamespace()
            ),
        ):
            result = self.service.military_action(
                0,
                {"operation": "create_operation", "name": "Local plan"},
                plan_only=True,
            )
        self.assertTrue(result["ok"])
        self.assertIsNone(calls[0][1]["executor"])

    def test_diplomacy_exception_preserves_harness_tick_event(self) -> None:
        self.allow_native_guard()
        class FakeDiplomacy:
            async def model_invocations(self, _country_id):
                raise RuntimeError("diplomacy unavailable")

        class FakeHarness:
            def configure_empire(self, *_args, **_kwargs):
                return {}

            def tick(self, *_args, **_kwargs):
                return {
                    "session_id": "default",
                    "country_id": "0",
                    "game_date": "2200.01.01",
                    "role_responses": [],
                    "errors": [],
                }

        self.service._diplomacy = FakeDiplomacy()
        observation = {
            "session_id": "default",
            "country_id": 0,
            "game_date": "2200.01.01",
            "snapshot_id": "a" * 64,
            "revision": 1,
            "timeline": 0,
            "domains": {},
            "errors": {},
        }
        with (
            patch.object(self.service, "empire_enabled", return_value=True),
            patch.object(self.service, "visible", return_value=observation),
            patch.object(self.service, "political_context", return_value={}),
            patch.object(self.service, "harness", return_value=FakeHarness()),
            patch.object(self.service, "_sync_diplomacy_date", return_value=True),
        ):
            result = self.service._run_empire(0, run_models=True)
        self.assertIn("diplomacy unavailable", result["diplomacy_triggers_error"])
        rows = self.service.store.db.execute(
            "SELECT payload FROM events WHERE session_id=? AND country_id=? AND kind=?",
            ("default", 0, "harness_tick"),
        ).fetchall()
        self.assertTrue(rows)
        self.assertIn("diplomacy_triggers_error", rows[-1]["payload"])

    def test_diplomacy_trigger_grant_denial_leaves_trigger_pending(self) -> None:
        self.allow_native_guard()
        calls = []

        class FakeDiplomacy:
            async def model_invocations(self, _country_id):
                return [
                    {"trigger_id": "pending-trigger", "kind": "meeting", "context": {}}
                ]

            async def finish_trigger(self, *_args):
                calls.append("finish")
                return {}

        harness = SimpleNamespace(
            run_diplomacy_trigger=lambda *_args, **_kwargs: calls.append("model")
        )
        self.service._diplomacy = FakeDiplomacy()
        result = self.service._run_diplomacy_triggers(0, harness, {})
        self.assertEqual(calls, [])
        self.assertEqual(result[0]["status"], "pending")
        self.assertTrue(result[0]["grant_required"])

    def test_diplomacy_session_preserves_claimables_and_policy_overrides(self) -> None:
        captured = {}

        class FakeAdapter:
            def __init__(self, _path, **_kwargs):
                pass

            async def start(self):
                return {"ok": True}

            async def configure_session(self, config):
                captured["config"] = config
                return {"ok": True}

            async def close(self):
                pass

        self.service.save_empire_config(
            0, {"roles": {"diplomacy": {"system_prompt": "FIRST PROMPT"}}}
        )
        self.service.save_empire_config(
            1, {"roles": {"diplomacy": {"system_prompt": "SECOND PROMPT"}}}
        )
        self.service.save_settings(
            {
                "diplomacy": {
                    "start_date": "2200.01.01",
                    "countries": [
                        {
                            "country_id": "0",
                            "display_name": "First",
                            "mxid": "@first:test",
                            "control": "llm",
                        },
                        {
                            "country_id": "1",
                            "display_name": "Second",
                            "mxid": "@second:test",
                            "control": "llm",
                        },
                    ],
                    "claimable_countries": [
                        {"country_id": "9", "display_name": "Neutral"}
                    ],
                    "policies": {"1": "EXPLICIT SECOND"},
                }
            }
        )
        with patch("iag.diplomacy.DiplomacyAdapter", FakeAdapter):
            self.service.diplomacy()
        config = captured["config"]
        self.assertEqual(config.claimable_countries[0].country_id, "9")
        self.assertEqual(config.policies["0"], "FIRST PROMPT")
        self.assertEqual(config.policies["1"], "EXPLICIT SECOND")

    def test_module_runtime_error_is_contained_at_startup(self) -> None:
        root = Path(self.temporary.name) / "modules"
        store = PlatformStore(Path(self.temporary.name) / "module-store.sqlite3")
        package = root / "galaxy_meeting" / "1-badmodule"
        package.mkdir(parents=True)
        (package / "module.json").write_text(
            json.dumps(
                {
                    "module_id": "galaxy_meeting",
                    "version": "1",
                    "api_version": 1,
                    "entrypoint": "ogas_galaxy_meeting",
                }
            ),
            encoding="utf-8",
        )
        entry = package / "ogas_galaxy_meeting"
        entry.mkdir()
        (entry / "__init__.py").write_text(
            "raise RuntimeError('fixture import failure')\n", encoding="utf-8"
        )
        files = {
            str(path.relative_to(package)).replace("\\", "/"): hashlib.sha256(
                path.read_bytes()
            ).hexdigest()
            for path in package.rglob("*")
            if path.is_file()
        }
        store.put(
            "modules",
            "galaxy_meeting",
            {
                "version": "1",
                "path": str(package),
                "enabled": True,
                "restart_required": True,
                "files": files,
            },
        )
        manager = ModuleManager(root, store)
        try:
            # Module activation happens in a fresh backend process. Other
            # repository tests import the optional source package at collection.
            with patch.dict(sys.modules):
                for name in list(sys.modules):
                    if name == "ogas_galaxy_meeting" or name.startswith(
                        "ogas_galaxy_meeting."
                    ):
                        sys.modules.pop(name)
                manager.activate()
            self.assertIn("RuntimeError", manager.errors["galaxy_meeting"])
            self.assertNotIn("galaxy_meeting", manager.loaded)
        finally:
            store.close()

    def test_rule_source_config_preserves_explicit_vanilla_and_launcher_modes(
        self,
    ) -> None:
        captured = []

        class FakeRuleService:
            package = {"status": "ready", "files": 0}
            index_source = "built"

            def __init__(self, **kwargs):
                captured.append(kwargs)

            def close(self):
                pass

        game_root = Path(self.temporary.name) / "game"
        dlc_path = Path(self.temporary.name) / "dlc_load.json"
        with (patch("iag.rules.RuleService", FakeRuleService),
              patch.object(self.service.executor, "capabilities", return_value={"tools": []})):
            self.service.save_settings({"game_root": str(game_root)})
            self.service.rules()
            self.assertEqual(captured[-1]["enabled_mods"], [])
            self.assertTrue(captured[-1]["read_launcher_order"])

            self.service._rules.close()
            self.service._rules = None
            self.service.save_settings(
                {
                    "enabled_mods": [],
                    "dlc_load_path": str(dlc_path),
                    "order_source": "frozen_fixture",
                }
            )
            self.service.rules()
        self.assertEqual(captured[-1]["enabled_mods"], [])
        self.assertFalse(captured[-1]["read_launcher_order"])
        self.assertEqual(captured[-1]["dlc_load_path"], str(dlc_path))
        self.assertEqual(captured[-1]["order_source"], "frozen_fixture")

    def test_empty_rules_query_has_clear_validation_error(self) -> None:
        with self.assertRaisesRegex(ValueError, "non-empty key or query"):
            self.service.query_rules({})

    def test_rule_native_validation_requires_isvalid_and_both_authority_proofs(
        self,
    ) -> None:
        candidate = RuleCandidateRequest(
            schema_version="iag.rules.candidate.v1",
            candidate_id="candidate-1",
            capability="stellaris.action.stop_research.v1",
            action_type="stop_research",
            action_version=1,
            parameters={"technology_id": "tech_lasers_1", "area": "physics"},
            parameter_provenance={},
            session_id="default",
            country_id=0,
            snapshot_sha256="a" * 64,
            observation_revision=1,
            timeline="0",
            game_date="2200.01.01",
            world_identity=42,
            native_game_date=101,
            rule_package_fingerprint="package",
            ast_fingerprint="ast",
            condition_truth=Truth.UNKNOWN,
            conditions=(),
            source_rules=(),
            uncertainties=(),
        )
        status = NativeSessionStatus(
            platform="windows-x64",
            game_version="4.5.2",
            build_id="build-12345678",
            mode=SessionMode.SINGLE_PLAYER,
            authority="fixture",
            current_in_game_idler=True,
            process_id=1,
            world_id=42,
            game_date=101,
            local_country_id=0,
            detail="fixture",
        )
        validated = []

        def validation(**kwargs):
            validated.append(kwargs)
            return NativeCompiledActionValidation(
                action_type="stop_research",
                action_version=1,
                country_id=0,
                expected_world_identity=42,
                world_identity=42,
                expected_game_date=101,
                game_date=101,
                status="native_valid",
                native_is_valid=True,
                actor_authority_verified=True,
                target_authority_verified=True,
                submitted=False,
                dispatched=False,
                execution_verified=False,
                detail="",
            )

        with (
            patch.object(self.service.executor, "native_status", return_value=status),
            patch.object(
                self.service.executor,
                "validate_native_action",
                side_effect=validation,
            ),
        ):
            evidence = self.service.validate_native_rule_candidate(candidate)
            checked = validate_native_candidate(
                candidate,
                self.service.validate_native_rule_candidate,
                package=SimpleNamespace(fingerprint="package"),
            )
        self.assertTrue(checked.dispatch_eligible)
        self.assertTrue(evidence.native_is_valid)
        self.assertEqual(validated[0]["world_id"], 42)
        self.assertEqual(validated[0]["game_date"], 101)

        missing_target = NativeCompiledActionValidation(
            action_type="stop_research",
            action_version=1,
            country_id=0,
            expected_world_identity=42,
            world_identity=42,
            expected_game_date=101,
            game_date=101,
            status="native_valid",
            native_is_valid=True,
            actor_authority_verified=True,
            target_authority_verified=False,
            submitted=False,
            dispatched=False,
            execution_verified=False,
            detail="",
        )
        with (
            patch.object(self.service.executor, "native_status", return_value=status),
            patch.object(
                self.service.executor,
                "validate_native_action",
                return_value=missing_target,
            ),
        ):
            checked = validate_native_candidate(
                candidate,
                self.service.validate_native_rule_candidate,
                package=SimpleNamespace(fingerprint="package"),
            )
        self.assertFalse(checked.dispatch_eligible)
        self.assertFalse(checked.native_is_valid)

        with patch.object(self.service.executor, "native_status", return_value=None):
            unsupported = self.service.validate_native_rule_candidate(candidate)
        self.assertEqual(unsupported.status, "unsupported")
        self.assertIsNone(unsupported.native_is_valid)

    def test_rules_world_uses_passive_native_identity_and_rechecks_freshness(
        self,
    ) -> None:
        observation = {
            "session_id": "default",
            "country_id": 0,
            "game_date": "2200.01.01",
            "snapshot_id": "a" * 64,
            "revision": 1,
            "timeline": 0,
            "domains": {"military": {"fleets": [], "systems": []}},
            "errors": {},
        }

        def native_status(world_id, game_date):
            return NativeSessionStatus(
                platform="windows-x64",
                game_version="4.5.2",
                build_id="build-12345678",
                mode=SessionMode.SINGLE_PLAYER,
                authority="fixture",
                current_in_game_idler=True,
                process_id=1,
                world_id=world_id,
                game_date=game_date,
                local_country_id=0,
                detail="fixture",
            )

        current = {"status": native_status(42, 101)}
        self.service.observations.snapshot = SimpleNamespace(
            identity=SimpleNamespace(sha256="a" * 64)
        )
        with (
            patch.object(self.service, "visible", return_value=observation),
            patch.object(
                self.service.executor,
                "native_status",
                side_effect=lambda: current["status"],
            ),
        ):
            world = self.service.rules_world(0)
            self.assertEqual(world.world_identity, 42)
            self.assertEqual(world.native_game_date, 101)
            self.assertTrue(world.is_current)
            current["status"] = native_status(43, 102)
            self.assertFalse(world.is_current)

    def test_rule_candidate_cache_is_isolated_by_country(self) -> None:
        candidate = SimpleNamespace(
            candidate_id="shared-id", session_id="default", country_id=0
        )
        resolution = SimpleNamespace(candidates=(candidate,))
        base = SimpleNamespace(
            resolve_candidates=lambda *_args, **_kwargs: resolution,
            validate_candidate=lambda *_args, **_kwargs: None,
        )
        first = _CountryScopedRuleService(base, "default", 0)
        second = _CountryScopedRuleService(base, "default", 1)
        first.resolve_candidates(
            "capability", world=SimpleNamespace(session_id="default", country_id=0)
        )
        self.assertIs(first.candidate("shared-id"), candidate)
        self.assertIsNone(second.candidate("shared-id"))

    def test_compiled_capabilities_receive_generic_native_validator(self) -> None:
        registered = []

        class FakeRules:
            def native_validator(self, _capability):
                return None

            def register_native_validator(self, capability, validator, *, source):
                registered.append((capability, validator, source))

        with patch.object(
            self.service.executor,
            "capabilities",
            return_value={
                "tools": [
                    {
                        "backend_id": "native_runtime",
                        "semantic_capability": "stellaris.action.alpha.v1",
                    },
                    {
                        "backend_id": "session_proxy",
                        "semantic_capability": "stellaris.action.beta.v1",
                    },
                ]
            },
        ):
            self.service._ensure_rule_native_validators(FakeRules())
        self.assertEqual(
            [item[0] for item in registered], ["stellaris.action.alpha.v1"]
        )
        self.assertEqual(registered[0][2], "platform.broker.validate_native_action")


if __name__ == "__main__":
    unittest.main()
