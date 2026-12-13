"""T-069: construction positions over the runtime query; waiting for a free Windows pipe instance."""
from __future__ import annotations

import json
import os
import threading
import time
import unittest
import uuid
from unittest.mock import patch

from iag.stellaris.execution.native_runtime import (
    NativeRuntimeClient,
    NativeRuntimeError,
    NativeRuntimeOutcome,
    NativeRuntimeResponse,
)


def response(payload: dict, *, outcome=NativeRuntimeOutcome.CONFIRMED, detail="construction_positions"):
    return NativeRuntimeResponse(request_id="r1", action="construction_positions", outcome=outcome,
                                 build_id="sha256:fixture", country_id=0, target_echo=json.dumps(payload),
                                 detail=detail)


class ConstructionPositionsTests(unittest.TestCase):
    def client(self):
        return NativeRuntimeClient.__new__(NativeRuntimeClient)

    def test_positions_follow_the_selector_index_and_keep_empty_slots(self):
        payload = {"schema": "ogas.construction_positions.v1", "country_id": 0, "colonies": [0, 7],
                   "building_types": ["building_a", "", "building_c"]}
        client = self.client()
        with patch.object(NativeRuntimeClient, "_request", return_value=response(payload)) as request:
            positions = client.construction_positions(request_id="r1", country_id=0)
        self.assertEqual(request.call_args.kwargs["action"], "construction_positions")
        self.assertEqual(positions, [
            {"index": 0, "building": "building_a", "colony": 0}, {"index": 1, "building": "building_a", "colony": 7},
            {"index": 4, "building": "building_c", "colony": 0}, {"index": 5, "building": "building_c", "colony": 7}])

    def test_foreign_or_refused_answers_raise(self):
        client = self.client()
        other = {"schema": "ogas.construction_positions.v1", "country_id": 1, "colonies": [1], "building_types": []}
        with patch.object(NativeRuntimeClient, "_request", return_value=response(other)):
            with self.assertRaises(NativeRuntimeError):
                client.construction_positions(request_id="r1", country_id=0)
        refused = response({"x": 1}, outcome=NativeRuntimeOutcome.REJECTED, detail="multiplayer_host_attempt")
        with patch.object(NativeRuntimeClient, "_request", return_value=refused):
            with self.assertRaisesRegex(NativeRuntimeError, "multiplayer_host_attempt"):
                client.construction_positions(request_id="r1", country_id=0)


@unittest.skipUnless(os.name == "nt", "Windows named pipes")
class WindowsPipeOpenTests(unittest.TestCase):
    def test_busy_pipe_waits_for_the_next_instance_and_other_errors_do_not(self):
        import ctypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateNamedPipeW.restype = ctypes.c_void_p
        kernel32.ConnectNamedPipe.argtypes = (ctypes.c_void_p, ctypes.c_void_p)
        kernel32.DisconnectNamedPipe.argtypes = (ctypes.c_void_p,)
        kernel32.CloseHandle.argtypes = (ctypes.c_void_p,)
        name = "\\\\.\\pipe\\ogas-t069-" + uuid.uuid4().hex
        server = kernel32.CreateNamedPipeW(name, 3, 0, 1, 4096, 4096, 0, None)
        self.addCleanup(kernel32.CloseHandle, server)
        first = open(name, "r+b", buffering=0)
        client = NativeRuntimeClient.__new__(NativeRuntimeClient)
        client.endpoint, client.timeout_seconds = name, 0.5
        with self.assertRaises(OSError) as busy:
            client._open_pipe()
        self.assertEqual(busy.exception.winerror, 231)

        def release():
            time.sleep(0.3)
            first.close()
            kernel32.DisconnectNamedPipe(server)
            kernel32.ConnectNamedPipe(server, None)

        threading.Thread(target=release, daemon=True).start()
        client.timeout_seconds = 5.0
        client._open_pipe().close()
        client.endpoint = name + "-missing"
        started = time.monotonic()
        with self.assertRaises(OSError) as missing:
            client._open_pipe()
        self.assertEqual(missing.exception.winerror, 2)
        self.assertLess(time.monotonic() - started, 1.0)


if __name__ == "__main__":
    unittest.main()
