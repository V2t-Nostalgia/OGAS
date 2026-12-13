from __future__ import annotations

import asyncio
import sys
import tempfile
import unittest
from pathlib import Path

MODULE_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MODULE_ROOT))

from ogas_galaxy_meeting.context import CountryIdentity, MeetingSettings
from ogas_galaxy_meeting.service import SessionConfig, create_service
from ogas_galaxy_meeting.system.gameDate import GameDate
from ogas_galaxy_meeting.transport import MemoryRoomTransport


class ScriptedSyncTransport(MemoryRoomTransport):
    """In-process transport whose sync stream is scripted by the test."""

    def __init__(self):
        super().__init__()
        self.sync_count = 0
        self.since_seen: list[str | None] = []

    async def sync(self, since, *, timeout_ms=0):
        self.sync_count += 1
        self.since_seen.append(since)
        room_id = next(iter(self.rooms), "!hall:local")
        if self.sync_count == 1:
            return {
                "next_batch": "sync-1",
                "rooms": [room_id],
                "events": [
                    {
                        "room_id": room_id,
                        "event_id": "$incoming-1",
                        "type": "message",
                        "sender": "@b:test",
                        "content": {"msgtype": "text", "body": "A hall proposal"},
                    }
                ],
            }
        return {"next_batch": "sync-2", "rooms": [room_id], "events": []}


class EmbeddedSyncTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.transport = ScriptedSyncTransport()
        self.service = create_service(Path(self.temp.name) / "sync.sqlite3", transport=self.transport)
        self.config = SessionConfig(
            session_id="sync-session",
            start_date=GameDate(year=2300, month=1, day=1),
            countries=[
                CountryIdentity(country_id="1", display_name="A", mxid="@a:test", control="llm"),
                CountryIdentity(country_id="2", display_name="B", mxid="@b:test"),
            ],
            settings=MeetingSettings(hall_messages=1),
        )
        self.service.configure_session(self.config)
        await self.service.ensure_lobby()

    async def asyncTearDown(self):
        self.service.close()
        self.temp.cleanup()

    async def test_sync_ingests_inbound_once_and_persists_cursor(self):
        first = await self.service.poll_transport_once(timeout_ms=0)
        self.assertEqual(first["processed"], 1)
        self.assertEqual(first["next_batch"], "sync-1")
        triggers = self.service.pending_triggers("1")
        self.assertEqual(triggers[0]["kind"], "hall_observation")
        second = await self.service.poll_transport_once(timeout_ms=0)
        self.assertEqual(second["processed"], 0)
        self.assertEqual(self.service.sync_cursor, "sync-2")
        self.assertEqual(len(self.service.political_context("1")["messages"]), 1)
        self.assertFalse(self.transport.sent)

        self.service.close()
        restarted_transport = ScriptedSyncTransport()
        restarted = create_service(
            Path(self.temp.name) / "sync.sqlite3",
            transport=restarted_transport,
        )
        self.assertEqual(restarted.sync_cursor, "sync-2")
        await restarted.poll_transport_once()
        self.assertEqual(restarted_transport.since_seen[0], "sync-2")
        restarted.close()
        self.service = create_service(
            Path(self.temp.name) / "sync.sqlite3", transport=ScriptedSyncTransport()
        )

    async def test_polling_task_starts_and_stops_cleanly(self):
        await self.service.start_polling(interval_seconds=0.01)
        await asyncio.sleep(0.03)
        await self.service.stop_polling()
        self.assertGreaterEqual(self.transport.sync_count, 1)
        self.assertIsNone(self.service._poll_task)
