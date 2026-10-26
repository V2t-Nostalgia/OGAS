from __future__ import annotations

import asyncio
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(PROJECT / "modules" / "galaxy_meeting"))
sys.path.insert(0, str(PROJECT / "src"))

from ogas_galaxy_meeting.context import SourceRef as ModuleSourceRef

from iag.diplomacy import (
    CountryIdentity,
    DiplomacyAdapter,
    SessionConfig,
    invocation_messages,
    run_model_triggers,
)

COUNTRIES = [
    CountryIdentity(country_id="1", display_name="Alpha", mxid="@a:test", control="llm"),
    CountryIdentity(country_id="2", display_name="Beta", mxid="@b:test", control="llm"),
    CountryIdentity(country_id="3", display_name="Gamma", mxid="@c:test"),
]


class AdapterTests(unittest.IsolatedAsyncioTestCase):
    async def test_operator_actions_cannot_be_forged_by_country(self):
        for action in ("settings_update", "game_session_end"):
            with self.assertRaises(PermissionError):
                await self.adapter.desktop_post("1", {"action": action, "settings": {}})
        result = await self.adapter.desktop_post("1", {
            "action": "settings_update", "settings": {"hall_messages": 5},
        }, operator=True)
        self.assertEqual(result["hall_messages"], 5)

    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.adapter = DiplomacyAdapter(
            Path(self.temp.name) / "diplomacy.sqlite3", transport_mode="memory"
        )
        self.config = SessionConfig(
            session_id="observation-session",
            start_date="2300.01.01",
            countries=COUNTRIES,
        )
        await self.adapter.configure_session(self.config)

    async def asyncTearDown(self):
        await self.adapter.close()
        self.temp.cleanup()

    async def test_desktop_post_derives_identity_from_route(self):
        await self.adapter.execute(
            "1",
            {
                "action": "meeting_request",
                "recipients": ["2"],
                "content": "Test meeting",
                "urgency": 2,
                "request_id": "00000000-0000-0000-0000-000000000001",
            },
        )
        with self.assertRaises(PermissionError):
            await self.adapter.desktop_post(
                "1",
                {
                    "action": "mail_send",
                    "recipients": ["2"],
                    "content": "forged",
                    "actor_mxid": "@c:test",
                },
            )
        view = await self.adapter.desktop_get("2")
        self.assertEqual(view["country"]["country_id"], "2")
        self.assertEqual(view["mode"], "local-memory")
        self.assertEqual(len(view["identities"]), 3)
        self.assertEqual(len(view["meetings"]), 1)
        self.assertEqual(view["commitments"], [])

    async def test_model_invocation_carries_policy_and_trigger_context(self):
        service = self.adapter._service
        service.set_policy(
            "2",
            "Preserve the corridor and favor observation over escalation.",
            effective_from=service.current_date,
            effective_to=None,
            provenance=ModuleSourceRef(kind="platform_policy", reference="policy:2:1"),
        )
        await self.adapter.execute(
            "1",
            {
                "action": "meeting_request",
                "recipients": ["2"],
                "content": "Observation meeting",
                "urgency": 2,
                "request_id": "00000000-0000-0000-0000-000000000002",
            },
        )
        invocations = await self.adapter.model_invocations("2")
        self.assertEqual(invocations[0]["kind"], "meeting_invitation")
        self.assertIn("corridor", invocations[0]["system_prompt"])
        self.assertEqual(invocations[0]["model_role"], "diplomacy")
        self.assertEqual(invocations[0]["output_contract"]["empty_list_means"], "NO_ACTION")
        context = await self.adapter.political_context("2")
        self.assertEqual(context["game_session_id"], "observation-session")
        self.assertEqual(context["policy"]["revision"], 1)

    async def test_trigger_to_harness_messages_and_finish_trigger(self):
        service = self.adapter._service
        service.set_policy(
            "2",
            "Use only formal diplomatic evidence.",
            effective_from=service.current_date,
            effective_to=None,
            provenance=ModuleSourceRef(kind="platform_policy", reference="policy:2:1"),
        )
        await self.adapter.execute(
            "1",
            {
                "action": "meeting_request",
                "recipients": ["2"],
                "content": "Trigger pipeline meeting",
                "urgency": 2,
                "request_id": "00000000-0000-0000-0000-000000000003",
            },
        )
        observed = {}

        def invoke(invocation):
            messages = invocation_messages(invocation)
            observed["system"] = messages[0]["content"]
            observed["trigger"] = invocation["trigger_id"]
            return {
                "actions": [
                    {
                        "action": "commitment_record",
                        "counterparty_ids": ["1"],
                        "text": "Attend the requested consultation",
                        "provenance": {
                            "kind": "diplomacy_model_decision",
                            "reference": invocation["trigger_id"],
                        },
                    }
                ]
            }

        result = await run_model_triggers(self.adapter, "2", invoke)
        self.assertEqual(result["completed"], 1)
        self.assertEqual(observed["system"], "Use only formal diplomatic evidence.")
        self.assertEqual(observed["trigger"], next(iter(result["results"])))
        self.assertTrue(next(iter(result["results"].values()))["0"]["ok"])
        commitments = (await self.adapter.political_context("2"))["commitments"]
        self.assertEqual(commitments[0]["text"], "Attend the requested consultation")
        self.assertEqual(await self.adapter.pending_triggers("2"), [])

    async def test_commitment_and_relation_convenience_api(self):
        commitment = await self.adapter.record_commitment(
            "1",
            counterparty_ids=["3"],
            text="Provide the agreed survey route",
            due_game_date="2301.01.01",
            provenance={"kind": "explicit_treaty", "reference": "treaty:route-1"},
            request_id="00000000-0000-0000-0000-000000000030",
        )
        duplicate = await self.adapter.record_commitment(
            "1",
            counterparty_ids=["3"],
            text="Provide the agreed survey route",
            due_game_date="2301.01.01",
            provenance={"kind": "explicit_treaty", "reference": "treaty:route-1"},
            request_id="00000000-0000-0000-0000-000000000030",
        )
        self.assertEqual(duplicate["commitment_id"], commitment["commitment_id"])
        updated = await self.adapter.update_commitment(
            "1",
            commitment_id=commitment["commitment_id"],
            state="fulfilled",
            evidence={"kind": "archived_event", "reference": "$route-delivered"},
        )
        relation = await self.adapter.set_relation(
            "1",
            to_country_id="3",
            state="friendly",
            score=25,
            provenance={"kind": "explicit_treaty", "reference": "treaty:route-1"},
        )
        self.assertEqual(updated["state"], "fulfilled")
        self.assertEqual(relation["state"], "friendly")
        self.assertEqual((await self.adapter.desktop_get("1"))["political_context"]["commitments"][0]["state"], "fulfilled")

    async def test_adapter_tick_polls_inbound_sync_without_sending(self):
        service = self.adapter._service
        lobby = await service.ensure_lobby()

        class FakeSyncTransport:
            identity = "fake-sync"
            sent = 0

            async def sync(self, since, *, timeout_ms=0):
                self.last_since = since
                return {
                    "next_batch": "adapter-sync-1",
                    "rooms": [lobby],
                    "events": [
                        {
                            "room_id": lobby,
                            "event_id": "$adapter-inbound",
                            "sender": "@c:test",
                            "type": "m.room.message",
                            "content": {"msgtype": "m.text", "body": "Tick-driven inbound"},
                        }
                    ],
                }

        transport = FakeSyncTransport()
        service.transport = transport
        result = await self.adapter.poll_transport_once()
        self.assertEqual(result["processed"], 1)
        self.assertEqual(result["next_batch"], "adapter-sync-1")
        self.assertEqual(transport.sent, 0)

    async def test_matrix_http_start_owns_polling_lifecycle(self):
        class FakeSyncTransport:
            identity = "fake-sync"

            def __init__(self):
                self.calls = 0

            async def sync(self, since, *, timeout_ms=0):
                self.calls += 1
                return {"next_batch": f"poll-{self.calls}", "events": [], "rooms": []}

        transport = FakeSyncTransport()
        adapter = DiplomacyAdapter(
            Path(self.temp.name) / "matrix.sqlite3", transport_mode="matrix_http"
        )
        adapter._ensure_service = lambda: self.adapter._service
        self.adapter._service.transport = transport
        await adapter.configure_session(self.config)
        adapter._service = self.adapter._service
        await adapter.start(poll_interval_seconds=0.01)
        await asyncio.sleep(0.03)
        await adapter.close()
        self.assertGreaterEqual(transport.calls, 1)
        self.adapter._service = None



    def test_external_bot_modes_are_rejected(self):
        for mode in ("astrbot_service", "astrbot_bridge"):
            with self.subTest(mode=mode), self.assertRaises(ValueError):
                DiplomacyAdapter("unused.sqlite3", transport_mode=mode)
