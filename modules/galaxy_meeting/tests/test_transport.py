from __future__ import annotations

import sys
import unittest
from pathlib import Path

MODULE_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MODULE_ROOT))

from ogas_galaxy_meeting.transport import DirectMatrixTransport, TransportUnavailable


class MatrixTransportTests(unittest.IsolatedAsyncioTestCase):
    async def test_direct_transport_uses_transaction_id_and_room_ownership(self):
        calls = []

        async def http_json(method, path, body):
            calls.append((method, path, body))
            if path == "/_matrix/client/v3/joined_rooms":
                return {"joined_rooms": []}
            if path.endswith("/state/m.room.encryption/"):
                return {}
            if path == "/_matrix/client/v3/createRoom":
                return {"room_id": "!new:test"}
            if "/send/m.room.message/" in path:
                return {"event_id": "$event"}
            if path.endswith("/members"):
                return {"chunk": [{"state_key": "@a:test", "content": {"membership": "join"}}]}
            raise AssertionError(path)

        transport = DirectMatrixTransport(
            "https://matrix.invalid", "secret-token", "@bot:test", http_json=http_json
        )
        room = await transport.ensure_lobby("session", "Hall", ["@a:test"])
        self.assertEqual(room, "!new:test")
        create = next(call for call in calls if call[1].endswith("/createRoom"))
        self.assertEqual(create[2]["initial_state"][0]["content"]["kind"], "lobby")
        self.assertNotIn("secret-token", repr(calls))
        event = await transport.send_message(
            room,
            {"msgtype": "m.text", "body": "explicit", "org.galaxymeeting.delivery_id": "delivery-1"},
            "txn/1",
        )
        self.assertEqual(event, "$event")
        send = next(call for call in calls if "/send/m.room.message/" in call[1])
        self.assertIn("txn%2F1", send[1])
        self.assertEqual(await transport.room_members(room), {"@a:test"})

    async def test_lost_create_response_is_recovered_from_ownership_marker(self):
        joined_calls = 0
        created = False

        async def http_json(method, path, body):
            nonlocal joined_calls, created
            if path == "/_matrix/client/v3/joined_rooms":
                joined_calls += 1
                return {"joined_rooms": ["!recovered:test"] if created else []}
            if path.endswith("/createRoom"):
                created = True
                raise TransportUnavailable("create accepted; response lost")
            if path.endswith("/state/org.ogas.galaxy_meeting.room/"):
                return {"session_id": "session", "kind": "lobby", "operation": "lobby"}
            raise AssertionError(path)

        transport = DirectMatrixTransport(
            "https://matrix.invalid", "secret-token", "@bot:test", http_json=http_json
        )
        room = await transport.ensure_lobby("session", "Hall", ["@a:test"])
        self.assertEqual(room, "!recovered:test")
        self.assertTrue(created)
        self.assertGreaterEqual(joined_calls, 2)
