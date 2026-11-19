import json
from unittest.mock import patch

import pytest

from iag.stellaris.execution.native_runtime import (
    NativeRuntimeClient, NativeRuntimeError, NATIVE_RUNTIME_BUILD_ID,
)


def test_guard_diagnostic_uses_correlated_exact_build_transport():
    client = NativeRuntimeClient("unused")
    payload = {"schema": "ogas.multiplayer_guard.v1", "installed": True,
               "sticky_locked": True, "write_allowed": False,
               "reason": "multiplayer_join_attempt", "process_id": 17, "process_start_ticks": "1234"}

    def reply(wire):
        protocol, request, action, country = wire.decode().strip().split("\t")
        assert (protocol, action, country) == ("IAG1", "inspect_multiplayer_guard", "0")
        return "\t".join((protocol, request, action, "confirmed", NATIVE_RUNTIME_BUILD_ID,
                          country, json.dumps(payload), "multiplayer_guard_status"))

    with patch.object(client, "_exchange", side_effect=reply):
        assert client.inspect_multiplayer_guard() == payload


@pytest.mark.parametrize("fault", ["build", "correlation", "schema", "denied"])
def test_guard_diagnostic_never_accepts_unqualified_response(fault):
    client = NativeRuntimeClient("unused")

    def reply(wire):
        protocol, request, action, country = wire.decode().strip().split("\t")
        return "\t".join((protocol, "wrong" if fault == "correlation" else request, action,
                          "rejected" if fault == "denied" else "confirmed",
                          "0" * 40 if fault == "build" else NATIVE_RUNTIME_BUILD_ID, country,
                          json.dumps({"schema": "wrong" if fault == "schema" else "ogas.multiplayer_guard.v1"}),
                          "guard_status"))

    with patch.object(client, "_exchange", side_effect=reply), pytest.raises(NativeRuntimeError):
        client.inspect_multiplayer_guard()
