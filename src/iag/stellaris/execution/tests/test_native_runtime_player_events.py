"""T-116: the Windows player-event requests' wire format and payload."""
from __future__ import annotations

import json
import unittest
from unittest.mock import patch

from iag.stellaris.execution.native_runtime import (
    NativeRuntimeClient, NativeRuntimeError, NativeRuntimeOutcome, NativeRuntimeResponse,
)

TOKEN = "cd" * 32
SESSION = {"country_id": 0, "world_identity": 11, "instance_id": 22, "token": TOKEN}


def response(action, payload="x", outcome=NativeRuntimeOutcome.CONFIRMED, detail="ok"):
    return NativeRuntimeResponse(request_id="r1", action=action, outcome=outcome, build_id="sha256:fixture",
                                 country_id=0, target_echo=payload, detail=detail)


class PlayerEventClientTests(unittest.TestCase):
    def client(self):
        return NativeRuntimeClient.__new__(NativeRuntimeClient)

    def test_query_carries_the_session_and_checks_the_schema(self):
        payload = {"schema": "ogas.player_events.v1", "country_id": 0, "events": [
            {"open_event_id": 1, "event_definition_id": 100001, "event_key": "advisor.1",
             "event_namespace": "advisor", "option_count": 4, "options": [
                 {"option_index": 0, "option_key": "advisor.1.option.advisor.1.a", "allowed": True},
                 {"option_index": 1, "option_key": "advisor.1.option.advisor.1.b", "allowed": True},
                 {"option_index": 2, "option_key": "advisor.1.option.advisor.1.c", "allowed": False},
                 {"option_index": 3, "option_key": "advisor.1.option.advisor.1.c", "allowed": True},
             ]}]}
        with patch.object(NativeRuntimeClient, "_request",
                          return_value=response("inspect_player_events", json.dumps(payload))) as request:
            state = self.client().player_events(request_id="r1", **SESSION)
        self.assertEqual(state, payload)
        self.assertEqual(request.call_args.kwargs["country_id"], 0)
        self.assertEqual(request.call_args.kwargs["action"], "inspect_player_events")
        self.assertEqual(request.call_args.kwargs["target_fields"], ("11", "22", TOKEN))
        with patch.object(NativeRuntimeClient, "_request",
                          return_value=response("inspect_player_events", json.dumps({"schema": "x"}))):
            with self.assertRaises(NativeRuntimeError):
                self.client().player_events(request_id="r1", **SESSION)

    def test_selection_wire_and_bounds(self):
        with patch.object(NativeRuntimeClient, "_request", return_value=response("select_player_event_option")) as request:
            self.client().select_player_event_option(request_id="r1", open_event_id=34, option_index=2, **SESSION)
        self.assertEqual(request.call_args.kwargs["action"], "select_player_event_option")
        self.assertEqual(request.call_args.kwargs["target_fields"], ("11", "22", TOKEN, "34", "2"))
        with patch.object(NativeRuntimeClient, "_request") as request:
            for bad in ({"option_index": 64}, {"open_event_id": -1}, {"token": "z" * 64}):
                arguments = {"request_id": "r1", "open_event_id": 1, "option_index": 0, **SESSION} | bad
                with self.subTest(bad=bad), self.assertRaises(NativeRuntimeError):
                    self.client().select_player_event_option(**arguments)
        request.assert_not_called()


if __name__ == "__main__":
    unittest.main()
