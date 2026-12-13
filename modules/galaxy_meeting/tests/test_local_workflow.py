from __future__ import annotations

import json
from uuid import UUID

from .test_workflow import WorkflowTests
from ogas_galaxy_meeting.local_transport import LocalTransport
from ogas_galaxy_meeting.service import create_service


class LocalWorkflowTests(WorkflowTests):
    """Run the domain workflow suite against the production, durable local transport."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.service.transport = self.transport = LocalTransport(
            self.db_path.with_suffix(".rooms.sqlite3")
        )
        await self.service.ensure_lobby()

    async def asyncTearDown(self):
        self.transport.close()
        await super().asyncTearDown()

    async def test_draft_persists_and_outsider_cannot_publish(self):
        draft = await self.service.execute_action("1", {
            "action": "joint_draft_create", "title": "Peace", "body": "Terms",
            "signatories": ["1", "2"], "publication_type": "joint_statement",
        })
        for country in ("1", "2"):
            await self.service.execute_action(country, {
                "action": "joint_draft_approve", **draft,
            })
        self.service.close()
        self.transport.close()
        self.transport = LocalTransport(self.db_path.with_suffix(".rooms.sqlite3"))
        self.service = create_service(self.db_path, transport=self.transport)
        restored = self.service.meeting_service.get_draft(UUID(draft["draft_id"]))
        self.assertEqual(len(restored.approvals), 2)
        with self.assertRaises(PermissionError):
            await self.service.execute_action("3", {
                "action": "joint_draft_publish", "draft_id": draft["draft_id"],
            })
        result = await self.service.execute_action("1", {
            "action": "joint_draft_publish", "draft_id": draft["draft_id"],
        })
        self.assertEqual(result["status"], "sent")
        self.assertEqual(len(self.service.view("3")["drafts"]), 0)

    async def test_speech_limit_requires_chairman(self):
        meeting_id, _ = await self.active_meeting()
        with self.assertRaises(PermissionError):
            await self.service.execute_action("2", {
                "action": "meeting_speech_limit", "meeting_session_id": meeting_id, "limit": 9,
            })
        result = await self.service.execute_action("1", {
            "action": "meeting_speech_limit", "meeting_session_id": meeting_id, "limit": 9,
        })
        self.assertEqual(result["speech_limit"], 9)

    async def test_membership_events_activate_meeting_after_join(self):
        request = await self.request_meeting()
        meeting_id = request["meeting_session_id"]
        for country in ("2", "3"):
            await self.service.execute_action(country, {
                "action": "meeting_invite_response", "meeting_session_id": meeting_id,
                "accept": True,
            })
        from ogas_galaxy_meeting.system.gameDate import GameDate
        await self.service.update_game_date(GameDate(year=2300, month=5, day=1))
        meeting = self.service.meeting_service.get_meeting(UUID(meeting_id))
        self.assertEqual(meeting.meeting_status.value, "active")
        self.assertEqual(self.transport.rooms[meeting.room_id].members, {"@a:test", "@b:test", "@c:test", "@ogas:local"})

    async def test_operator_end_archives_and_does_not_reactivate(self):
        await self.active_meeting()
        result = await self.service.end_session()
        self.assertEqual(result["status"], "ended")
        self.assertGreater(self.service.db.execute("SELECT COUNT(*) FROM archives").fetchone()[0], 0)
        view = self.service.view("1")
        self.assertIn("room_events", view["archives"][0])
        self.assertIn("room_events", view["room_archives"][0])
        with self.assertRaises(ValueError):
            await self.service.execute_action("1", {"action": "mail_send", "recipients": ["2"], "content": "late"})

    async def test_legacy_matrix_shaped_history_remains_readable(self):
        """Rooms, mail and archives recorded with Matrix-shaped identifiers stay
        readable under the embedded transport; the identifiers are data, not a
        protocol dependency."""
        await self.active_meeting()
        await self.service.end_session()
        legacy_room = "!legacy-room:matrix.example.org"
        legacy_event = "$legacy-event:matrix.example.org"
        self.service.room_records[legacy_room] = {
            "game_session_id": self.service.session_id,
            "kind": "private",
            "name": "Legacy private channel",
            "members": ["@a:test", "@b:test"],
        }
        raw_event = {
            "room_id": legacy_room,
            "event_id": legacy_event,
            "sender": "@b:test",
            "type": "m.room.message",
            "content": {"msgtype": "m.text", "body": "legacy inbound"},
        }
        self.service.db.execute(
            "INSERT OR IGNORE INTO messages(session_id,room_id,event_id,content) VALUES (?,?,?,?)",
            (self.service.session_id, legacy_room, legacy_event, json.dumps(raw_event, ensure_ascii=False)),
        )
        self.service.db.execute(
            "INSERT OR REPLACE INTO archives VALUES (?,?,?)",
            ("room:legacy-archive", self.service.session_id, json.dumps(
                {"room": {"room_id": legacy_room, "members": ["@a:test", "@b:test"]}, "raw_matrix": [raw_event]},
                ensure_ascii=False)),
        )
        self.service.save()
        self.service.close()
        self.transport.close()
        self.transport = LocalTransport(self.db_path.with_suffix(".rooms.sqlite3"))
        self.service = create_service(self.db_path, transport=self.transport)
        view = self.service.view("1")
        self.assertEqual(view["status"], "ended")
        legacy_rooms = [room for room in view["rooms"] if room["room_id"] == legacy_room]
        self.assertEqual(len(legacy_rooms), 1)
        legacy_messages = [item for item in view["messages"] if item.get("event_id") == legacy_event]
        self.assertEqual(len(legacy_messages), 1)
        self.assertEqual(legacy_messages[0]["content"]["body"], "legacy inbound")
        room_archives = [doc for doc in view["room_archives"] if doc["room"]["room_id"] == legacy_room]
        self.assertEqual(len(room_archives), 1)
        self.assertEqual(room_archives[0]["raw_matrix"][0]["event_id"], legacy_event)
