from __future__ import annotations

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
        with self.assertRaises(ValueError):
            await self.service.execute_action("1", {"action": "mail_send", "recipients": ["2"], "content": "late"})
