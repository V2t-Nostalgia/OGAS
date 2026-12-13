"""T-101: the Windows pause-control requests' wire format and the status payload."""
from __future__ import annotations

import json
import unittest
from unittest.mock import patch

from iag.stellaris.execution.native_runtime import (
    NativeRuntimeClient,
    NativeRuntimeError,
    NativeRuntimeOutcome,
    NativeRuntimeResponse,
    classify_pause_source,
)

TOKEN = "ab" * 32


def response(action, payload="request_pause", *, outcome=NativeRuntimeOutcome.CONFIRMED, detail="ok"):
    return NativeRuntimeResponse(request_id="r1", action=action, outcome=outcome, build_id="sha256:fixture",
                                 country_id=0, target_echo=payload, detail=detail)


class PauseControlClientTests(unittest.TestCase):
    def client(self):
        return NativeRuntimeClient.__new__(NativeRuntimeClient)

    def test_grant_pause_resume_carry_the_bound_session(self):
        client = self.client()
        cases = {"grant": ("pause_control_grant", ("11", "22", TOKEN, "allow")),
                 "revoke": ("pause_control_grant", ("11", "22", TOKEN, "revoke")),
                 "pause": ("request_pause", ("11", "22", TOKEN)),
                 "resume": ("request_resume", ("11", "22", TOKEN))}
        for operation, (action, fields) in cases.items():
            with self.subTest(operation=operation), patch.object(
                    NativeRuntimeClient, "_request", return_value=response(action)) as request:
                client.pause_control(request_id="r1", operation=operation, country_id=0, world_identity=11,
                                     instance_id=22, token=TOKEN)
            self.assertEqual(request.call_args.kwargs["action"], action)
            self.assertEqual(request.call_args.kwargs["target_fields"], fields)
            self.assertEqual(request.call_args.kwargs["country_id"], 0)

    def test_invalid_selectors_never_reach_the_pipe(self):
        client = self.client()
        with patch.object(NativeRuntimeClient, "_request") as request:
            for kwargs in ({"operation": "toggle"}, {"world_identity": 0}, {"token": "x" * 64},
                           {"country_id": -1}):
                arguments = {"request_id": "r1", "operation": "pause", "country_id": 0, "world_identity": 11,
                             "instance_id": 22, "token": TOKEN} | kwargs
                with self.subTest(arguments=kwargs), self.assertRaises(NativeRuntimeError):
                    client.pause_control(**arguments)
        request.assert_not_called()

    def test_status_requires_its_schema(self):
        client = self.client()
        payload = {"schema": "ogas.pause_control.v1", "permitted": False, "paused": True,
                   "pause_locked": False, "paused_by": "other", "ogas_pause_owned": False, "country_id": 0}
        with patch.object(NativeRuntimeClient, "_request",
                          return_value=response("pause_control_status", json.dumps(payload))):
            self.assertEqual(client.pause_control_status(request_id="r1")["paused_by"], "other")
        with patch.object(NativeRuntimeClient, "_request",
                          return_value=response("pause_control_status", json.dumps({"schema": "x"}))):
            with self.assertRaises(NativeRuntimeError):
                client.pause_control_status(request_id="r1")

    def test_scoped_status_uses_existing_session_selectors(self):
        payload = {"schema": "ogas.pause_control.v1", "game_date": "2201.12.29",
                   "open_events": {"count": 0, "events": [], "truncated": False}}
        with patch.object(NativeRuntimeClient, "_request",
                          return_value=response("pause_control_status", json.dumps(payload))) as request:
            client = self.client()
            self.assertEqual(client.pause_control_status(request_id="r1", country_id=0, world_identity=11,
                                                         instance_id=22, token=TOKEN), payload)
            self.assertEqual(request.call_args.kwargs["target_fields"], ("11", "22", TOKEN))
            client.pause_control_status(request_id="r1")
            self.assertEqual(request.call_args.kwargs["target_fields"], ())
            with self.assertRaises(NativeRuntimeError):
                client.pause_control_status(request_id="r1", country_id=0)

    def test_scoped_save_signal_preserves_pause_ownership_and_unknown(self):
        client = self.client()
        for saving in (True, False, None):
            payload = {"schema": "ogas.pause_control.v1", "paused": True,
                       "pause_locked": False, "paused_by": "other",
                       "ogas_pause_owned": False, "save_in_progress": saving}
            with self.subTest(saving=saving), patch.object(
                    NativeRuntimeClient, "_request",
                    return_value=response("pause_control_status", json.dumps(payload))):
                result = client.pause_control_status(request_id="r1", country_id=0,
                    world_identity=11, instance_id=22, token=TOKEN)
            self.assertEqual(result, payload)
            self.assertIs(result["save_in_progress"], saving)
            self.assertFalse(result["ogas_pause_owned"])

    def test_classifies_only_one_new_same_day_event_from_the_same_observation(self):
        date = "2201.12.29"
        old = {"open_event_id": 1, "event_key": "first_contact.1", "opened_date": None}
        survey = {"open_event_id": 3, "event_key": "country.50", "opened_date": date}

        def snapshot(owner, events, **evidence):
            return {"paused_by": owner, "paused": owner != "none", "game_date": date,
                    "open_events": {"count": len(events), "events": events, "truncated": False,
                                    "country_id": 0, "process_start_ticks": "123", "epoch": 1} | evidence}

        before = snapshot("none", [old])
        paused = snapshot("other", [old, survey])
        self.assertEqual(classify_pause_source(before, paused), {"source": "event_popup", "event_key": "country.50"})
        unknown = {"source": "unknown"}
        for sample in (
            snapshot("other", [old]),
            snapshot("other", [old, survey | {"opened_date": "2201.12.28"}]),
            snapshot("other", [old, survey | {"opened_date": None}]),
            snapshot("other", [old, survey, survey | {"open_event_id": 4}]),
            snapshot("other", [old, survey], truncated=True),
            snapshot("other", [old, survey], epoch=2),
            snapshot("other", [old, survey], process_start_ticks="456"),
            snapshot("other", [old, survey], country_id=1),
            snapshot("ogas", [old, survey]),
        ):
            with self.subTest(sample=sample):
                self.assertEqual(classify_pause_source(before, sample), unknown)
        self.assertEqual(classify_pause_source(None, paused), unknown)
        self.assertEqual(classify_pause_source(paused, paused), unknown)


if __name__ == "__main__":
    unittest.main()
