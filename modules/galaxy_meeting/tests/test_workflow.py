from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import UUID

MODULE_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MODULE_ROOT))

from ogas_galaxy_meeting.context import (
    CountryIdentity,
    IdentityControl,
    SourceRef,
)
from ogas_galaxy_meeting.mail.base import RoomSession
from ogas_galaxy_meeting.mail.diplomacy.DiplomaticNote import (
    MessageNote,
    MessagePayload,
    VisibilityRange,
)
from ogas_galaxy_meeting.service import SessionConfig, create_service
from ogas_galaxy_meeting.system.gameDate import GameDate
from ogas_galaxy_meeting.transport import MemoryMatrixTransport

COUNTRIES = [
    CountryIdentity(country_id="1", display_name="Alpha", mxid="@a:test", control=IdentityControl.LLM),
    CountryIdentity(country_id="2", display_name="Beta", mxid="@b:test", control=IdentityControl.LLM),
    CountryIdentity(country_id="3", display_name="Gamma", mxid="@c:test"),
]


class WorkflowTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp.name) / "meeting.sqlite3"
        self.transport = MemoryMatrixTransport()
        self.service = create_service(self.db_path, transport=self.transport)
        self.service.configure_session(
            SessionConfig(
                session_id="campaign-1",
                start_date=GameDate(year=2300, month=1, day=1),
                countries=COUNTRIES,
            )
        )
        await self.service.ensure_lobby()

    async def asyncTearDown(self):
        self.service.close()
        self.temp.cleanup()

    async def request_meeting(self) -> dict:
        return await self.service.execute_action(
            "1",
            {
                "action": "meeting_request",
                "recipients": ["2", "3"],
                "content": "Consultation on the border",
                "urgency": 2,
                "request_id": "00000000-0000-0000-0000-000000000010",
            },
        )

    async def active_meeting(self) -> tuple[str, str]:
        request = await self.request_meeting()
        meeting_id = request["meeting_session_id"]
        for country in ("2", "3"):
            await self.service.execute_action(
                country,
                {"action": "meeting_invite_response", "meeting_session_id": meeting_id, "accept": True},
            )
        await self.service.update_game_date(GameDate(year=2300, month=5, day=1))
        meeting = self.service.meeting_service.meetings[UUID(meeting_id)]
        for identity in COUNTRIES:
            self.transport.join(meeting.room_id, identity.mxid)
        await self.service.refresh_meeting_members(UUID(meeting_id))
        meeting = self.service.meeting_service.meetings[UUID(meeting_id)]
        self.assertEqual(meeting.meeting_status.value, "active")
        return meeting_id, meeting.room_id

    async def test_meeting_signature_publication_archive_and_cleanup(self):
        meeting_id, room_id = await self.active_meeting()
        draft = await self.service.execute_action(
            "1",
            {
                "action": "joint_draft_create",
                "meeting_session_id": meeting_id,
                "room_id": room_id,
                "publication_type": "joint_statement",
                "title": "Border understanding",
                "body": "The three empires will keep the corridor open.",
                "signatories": ["1", "2", "3"],
                "request_id": "00000000-0000-0000-0000-000000000011",
            },
        )
        revised = await self.service.execute_action(
            "1",
            {
                "action": "joint_draft_revise",
                "draft_id": draft["draft_id"],
                "title": "Border understanding",
                "body": "The corridor remains open to civilian traffic.",
            },
        )
        self.assertEqual(revised["revision"], 2)
        self.assertEqual(revised["approvals"], [])
        self.assertNotEqual(revised["document_hash"], draft["document_hash"])

        for country in ("1", "2", "3"):
            approved = await self.service.execute_action(
                country,
                {
                    "action": "joint_draft_approve",
                    "draft_id": draft["draft_id"],
                    "revision": 2,
                    "document_hash": revised["document_hash"],
                },
            )
        self.assertEqual(approved["status"], "approved")
        published = await self.service.execute_action(
            "1", {"action": "joint_draft_publish", "draft_id": draft["draft_id"]}
        )
        self.assertEqual(published["status"], "sent")
        completed = await self.service.execute_action(
            "1", {"action": "meeting_complete", "meeting_session_id": meeting_id}
        )
        self.assertEqual(completed["meeting_status"], "completed")
        self.assertIn(room_id, self.transport.dissolved)
        row = self.service.db.execute("SELECT COUNT(*) FROM archives").fetchone()
        self.assertEqual(row[0], 1)

    async def test_casual_chat_does_not_create_commitment_or_outbound_reply(self):
        lobby = self.service.lobby_room_id
        sent_before = len(self.transport.sent)
        await self.service.record_matrix_message(
            {
                "room_id": lobby,
                "event_id": "$chat-1",
                "sender": "@b:test",
                "type": "m.room.message",
                "content": {"msgtype": "m.text", "body": "Perhaps one day we should consider a promise."},
            }
        )
        self.assertEqual(self.service.list_commitments("1"), [])
        self.assertEqual(len(self.transport.sent), sent_before)
        with self.assertRaises(ValueError):
            self.service.record_commitment(
                "1",
                {
                    "counterparty_ids": ["2"],
                    "text": "A promise inferred from chat",
                    "provenance": SourceRef(kind="casual_chat", reference="$chat-1").model_dump(mode="json"),
                },
            )
        commitment = self.service.record_commitment(
            "1",
            {
                "counterparty_ids": ["2"],
                "text": "Maintain the border corridor",
                "provenance": {"kind": "diplomatic_note", "reference": "mail:123"},
            },
        )
        updated = self.service.update_commitment(
            "1",
            {
                "commitment_id": commitment["commitment_id"],
                "state": "fulfilled",
                "evidence": {"kind": "archived_matrix_event", "reference": "$receipt"},
            },
        )
        self.assertEqual(updated["state"], "fulfilled")
        self.assertEqual(updated["fulfillment"][0]["reference"], "$receipt")
        self.assertEqual(self.service.view("3")["commitments"], [])

    async def test_delivered_trigger_is_frozen_and_later_message_is_new_work(self):
        _, room_id = await self.active_meeting()
        for event_id, body in (("$one", "First complete statement"), ("$two", "A later amendment")):
            await self.service.record_matrix_message(
                {
                    "room_id": room_id,
                    "event_id": event_id,
                    "sender": "@a:test",
                    "type": "m.room.message",
                    "content": {"msgtype": "m.text", "body": body},
                }
            )
        pending = self.service.pending_triggers("2")
        discussions = [item for item in pending if item["kind"] == "meeting_discussion"]
        self.assertEqual(len(discussions), 2)
        first = discussions[0]
        first_text = first["context"]["messages"][0]["content"]["body"]
        await self.service.finish_trigger(first["id"], "2", [])
        later = [
            item
            for item in self.service.pending_triggers("2")
            if item["kind"] == "meeting_discussion"
        ]
        self.assertEqual(len(later), 1)
        self.assertEqual(first["context"]["messages"][0]["content"]["body"], first_text)
        self.assertEqual(later[0]["context"]["messages"][0]["event_id"], "$two")

    async def test_session_and_commitments_recover_from_sqlite(self):
        created = self.service.record_commitment(
            "1",
            {
                "counterparty_ids": ["2"],
                "text": "Share survey data",
                "provenance": {"kind": "explicit_treaty", "reference": "treaty:7"},
            },
        )
        self.service.close()
        reopened = create_service(self.db_path, transport=MemoryMatrixTransport())
        self.assertEqual(reopened.session_id, "campaign-1")
        self.assertEqual(reopened.list_commitments("1")[0]["commitment_id"], created["commitment_id"])
        reopened.close()
        self.service = create_service(self.db_path, transport=MemoryMatrixTransport())

    async def test_signed_metadata_is_scoped_and_not_a_commitment(self):
        result = self.service.ingest_signed_documents(
            "1",
            [
                {
                    "document_id": "harness-doc-1",
                    "signed_by_country_ids": ["1", "2"],
                    "recipient_country_ids": ["3"],
                    "signature": "external-signature-ref",
                    "signature_verified": True,
                    "document": {"title": "Transit accord", "body": "Open corridor"},
                    "provenance": {"kind": "harness_signature", "reference": "audit:9"},
                }
            ],
        )
        self.assertEqual(result["count"], 1)
        self.assertEqual(len(self.service.political_context("3")["signed_documents"]), 1)
        self.assertEqual(self.service.list_commitments("1"), [])
        with self.assertRaises(PermissionError):
            self.service.ingest_signed_documents(
                "3",
                [
                    {
                        "document_id": "outside",
                        "signed_by_country_ids": ["1", "2"],
                        "signature": "ref",
                        "document": "secret",
                        "provenance": {"kind": "harness", "reference": "x"},
                    }
                ],
            )

    async def test_human_speech_waits_for_silence_and_counts_one_turn(self):
        meeting_id, room_id = await self.active_meeting()
        with patch("ogas_galaxy_meeting.service.time.time", return_value=1000):
            await self.service.record_matrix_message(
                {
                    "room_id": room_id,
                    "event_id": "$human-1",
                    "sender": "@c:test",
                    "type": "m.room.message",
                    "content": {"msgtype": "m.text", "body": "First segment"},
                }
            )
        with patch("ogas_galaxy_meeting.service.time.time", return_value=1100):
            await self.service.record_matrix_message(
                {
                    "room_id": room_id,
                    "event_id": "$human-2",
                    "sender": "@c:test",
                    "type": "m.room.message",
                    "content": {"msgtype": "m.text", "body": " second segment"},
                }
            )
        self.service.flush_batches(now=1120)
        self.assertFalse(
            [item for item in self.service.pending_triggers("1") if item["kind"] == "meeting_discussion"]
        )
        self.service.flush_batches(now=1220)
        discussions = [
            item for item in self.service.pending_triggers("1") if item["kind"] == "meeting_discussion"
        ]
        self.assertEqual(len(discussions), 1)
        self.assertEqual(len(discussions[0]["context"]["messages"]), 2)
        meeting = self.service.meeting_service.meetings[UUID(meeting_id)]
        self.assertEqual(meeting.speech_count, 1)

    async def test_uncertain_send_is_not_blindly_repeated(self):
        class UncertainTransport(MemoryMatrixTransport):
            async def send_message(self, room_id, content, txn_id):
                raise ConnectionError("response lost after acceptance")

        self.service.transport = UncertainTransport()
        result = await self.service.execute_action(
            "1",
            {
                "action": "mail_send",
                "recipients": ["2"],
                "content": "A private overture",
                "visibility": "private",
                "msg_type": "message",
                "request_id": "00000000-0000-0000-0000-000000000020",
            },
        )
        self.assertEqual(result["status"], "uncertain")
        entry = self.service.outbox[result["mail_id"]]
        self.assertEqual(entry["status"], "uncertain")
        reconciled = await self.service.reconcile_delivery("1", result["mail_id"])
        self.assertEqual(reconciled["status"], "uncertain")
        self.assertEqual(self.service.outbox[result["mail_id"]]["status"], "uncertain")

    async def test_private_note_metadata_is_hidden_from_third_country(self):
        lobby = self.service.lobby_room_id
        mail = MessageNote(
            fromPoliticalEntityRef=[COUNTRIES[0].political_ref()],
            toPoliticalEntityRef=[COUNTRIES[1].political_ref()],
            selectedRoom=RoomSession(room=lobby),
            content="Private observation",
            visibility=VisibilityRange.PRIVATE,
            payload=MessagePayload(subject="Eyes only"),
        )
        await self.service.record_matrix_message(
            {
                "room_id": lobby,
                "event_id": "$private-note-1",
                "sender": "@a:test",
                "type": "m.room.message",
                "content": {
                    "msgtype": "m.notice",
                    "body": "Private observation",
                    "org.galaxymeeting.mail": mail.model_dump(mode="json"),
                },
            }
        )
        self.assertEqual(len(self.service.view("2")["notes"]), 1)
        self.assertEqual(self.service.view("3")["notes"], [])
        self.assertEqual(self.service.political_context("3")["mail"], [])

    async def test_membership_events_activate_meeting_after_join(self):
        request = await self.request_meeting()
        meeting_id = request["meeting_session_id"]
        for country in ("2", "3"):
            await self.service.execute_action(
                country,
                {"action": "meeting_invite_response", "meeting_session_id": meeting_id, "accept": True},
            )
        await self.service.update_game_date(GameDate(year=2300, month=5, day=1))
        meeting = self.service.meeting_service.meetings[UUID(meeting_id)]
        self.assertEqual(meeting.meeting_status.value, "convening")
        for identity in COUNTRIES:
            self.transport.join(meeting.room_id, identity.mxid)
            await self.service.record_matrix_message(
                {
                    "room_id": meeting.room_id,
                    "event_id": f"$join-{identity.country_id}",
                    "sender": identity.mxid,
                    "type": "m.room.member",
                    "state_key": identity.mxid,
                    "content": {"membership": "join"},
                }
            )
        self.assertEqual(
            self.service.meeting_service.meetings[UUID(meeting_id)].meeting_status.value,
            "active",
        )
