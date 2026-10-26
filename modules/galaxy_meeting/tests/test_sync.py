from __future__ import annotations

import asyncio
import sys
import tempfile
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlparse

MODULE_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MODULE_ROOT))

from ogas_galaxy_meeting.context import CountryIdentity, MeetingSettings
from ogas_galaxy_meeting.service import SessionConfig, create_service
from ogas_galaxy_meeting.system.gameDate import GameDate
from ogas_galaxy_meeting.transport import DirectMatrixTransport


class FakeMatrixSyncHTTP:
    def __init__(self):
        self.calls = []
        self.sync_count = 0
        self.created = False

    async def __call__(self, method, path, body):
        self.calls.append((method, path, body))
        parsed = urlparse(path)
        if parsed.path == "/_matrix/client/v3/joined_rooms":
            return {"joined_rooms": ["!hall:test"] if self.created else []}
        if parsed.path == "/_matrix/client/v3/createRoom":
            self.created = True
            return {"room_id": "!hall:test"}
        if parsed.path.endswith("/state/m.room.encryption/"):
            return {}
        if parsed.path == "/_matrix/client/v3/sync":
            self.sync_count += 1
            if self.sync_count == 1:
                return {
                    "next_batch": "sync-1",
                    "rooms": {
                        "join": {
                            "!hall:test": {
                                "state": {"events": []},
                                "timeline": {
                                    "events": [
                                        {
                                            "event_id": "$incoming-1",
                                            "type": "m.room.message",
                                            "sender": "@b:test",
                                            "content": {"msgtype": "m.text", "body": "A hall proposal"},
                                        }
                                    ]
                                },
                            }
                        }
                    },
                }
            return {"next_batch": "sync-2", "rooms": {"join": {"!hall:test": {"timeline": {"events": []}}}}}
        raise AssertionError((method, path))


class MatrixSyncTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.http = FakeMatrixSyncHTTP()
        self.transport = DirectMatrixTransport(
            "https://matrix.invalid", "test-token", "@bot:test", http_json=self.http
        )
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
        self.assertFalse(any(method in {"PUT", "POST"} and "/send/" in path for method, path, _ in self.http.calls))

        self.service.close()
        restarted_http = FakeMatrixSyncHTTP()
        restarted_http.created = True
        restarted = create_service(
            Path(self.temp.name) / "sync.sqlite3",
            transport=DirectMatrixTransport(
                "https://matrix.invalid", "test-token", "@bot:test", http_json=restarted_http
            ),
        )
        self.assertEqual(restarted.sync_cursor, "sync-2")
        await restarted.poll_transport_once()
        sync_call = next(path for method, path, _ in restarted_http.calls if urlparse(path).path.endswith("/sync"))
        self.assertEqual(parse_qs(urlparse(sync_call).query)["since"], ["sync-2"])
        restarted.close()
        self.service = create_service(
            Path(self.temp.name) / "sync.sqlite3", transport=DirectMatrixTransport(
                "https://matrix.invalid", "test-token", "@bot:test", http_json=FakeMatrixSyncHTTP()
            )
        )

    async def test_polling_task_starts_and_stops_cleanly(self):
        await self.service.start_polling(interval_seconds=0.01)
        await asyncio.sleep(0.03)
        await self.service.stop_polling()
        self.assertGreaterEqual(self.http.sync_count, 1)
        self.assertIsNone(self.service._poll_task)
