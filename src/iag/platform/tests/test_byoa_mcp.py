"""Exercise actual stdio framing and the authenticated backend path."""
from contextlib import contextmanager
import json
import os
import subprocess
import sys
from zipfile import ZipFile

from iag.platform.byoa import MANAGEMENT
from iag.platform.tests.test_byoa import fixture, issue, wire


@contextmanager
def client(origin, token):
    env = {**os.environ, "OGAS_BYOA_URL": origin, "OGAS_BYOA_TOKEN": token}
    with subprocess.Popen([sys.executable, "-m", "iag.platform.byoa_mcp"],
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=env) as process:
        seq = 0

        def rpc(method, params=None, *, notify=False):
            nonlocal seq
            seq += 1
            message = {"jsonrpc": "2.0", "method": method, "params": params or {}}
            if not notify:
                message["id"] = seq
            process.stdin.write(json.dumps(message).encode() + b"\n")
            process.stdin.flush()
            if notify:
                return
            reply = json.loads(process.stdout.readline())
            assert reply["id"] == seq and reply["jsonrpc"] == "2.0"
            return reply["result"]

        assert rpc("initialize", {"protocolVersion": "2025-11-25"})["capabilities"] == {"tools": {}}
        rpc("notifications/initialized", notify=True)
        try:
            yield rpc
        finally:
            process.stdin.close()
            assert process.wait(timeout=10) == 0


def get_result(rpc, name, params=None, *, status=200):
    payload = rpc("tools/call", {"name": name, "arguments": params or {}})
    body = payload["structuredContent"]
    assert json.loads(payload["content"][0]["text"]) == body
    assert payload["isError"] == (status >= 400), body
    assert body.get("http_status", 200) == status
    return body


def test_stdio_tools_preserve_http_payload_and_scope(tmp_path, wire):
    service = fixture(tmp_path)
    call = wire(service)
    scope = issue(call)
    with client(call.origin, scope["bearer"]) as rpc:
        tools = rpc("tools/list")["tools"]
        values = {tool["name"] for tool in tools}
        assert values == {"identity", "observation", "tools", "quote", "window", "receipt", "events",
                          "review_offers", "review_status", "review_targets", "review_result", "window_complete", "submit_action"}
        assert {tool["name"] for tool in tools if not tool["annotations"]["readOnlyHint"]} == {
            "review_result", "window_complete", "submit_action",
        }
        assert get_result(rpc, "identity")["country_id"] == 0
        assert get_result(rpc, "observation", {"section": "systems", "offset": 0, "limit": 1})["data"]["items"]
        foreign = get_result(rpc, "observation", {"section": "economy", "country_id": 2}, status=403)
        assert foreign["code"] == "country_outside_binding"
        assert get_result(rpc, "quote", {"action_type": "start_research", "target": {}})["status"] == "unavailable"
        assert get_result(rpc, "window") == {
            "open": False, "window_seq": None, "game_date": service.observations.game_date,
            "source": None, "submission_enabled": False,
        }
        assert get_result(rpc, "events") == {"events": [], "latest_seq": 0, "scanned_through": 0}
        assert get_result(rpc, "receipt", {"request_id": "local-1"}, status=404)["code"] == "receipt_not_found"
        call(MANAGEMENT + "/" + scope["token"]["token_id"], method="DELETE")
        assert get_result(rpc, "identity", status=401)["code"] == "invalid_external_token"


def test_mcp_rechecks_ironman_and_multiplayer_on_existing_tokens(tmp_path, wire):
    service = fixture(tmp_path)
    call = wire(service)
    normal = issue(call)
    omni = issue(call, "omniscient_read")
    configured_save = service.observations.original
    with ZipFile(configured_save) as archive:
        meta, state = archive.read("meta"), archive.read("gamestate")
    with client(call.origin, omni["bearer"]) as rpc:
        assert get_result(rpc, "observation", {"section": "countries", "limit": 1})["data"]["items"]
        with ZipFile(configured_save, "w") as archive:
            archive.writestr("meta", meta + b"\nironman=yes\n")
            archive.writestr("gamestate", state)
        service.observations.update(service.settings(), service.session_id)
        denied = get_result(rpc, "observation", {"section": "countries"}, status=403)
        assert denied["code"] == "omniscient_unavailable_in_ironman"
    with client(call.origin, normal["bearer"]) as rpc:
        assert get_result(rpc, "identity")["country_id"] == 0
        with ZipFile(configured_save, "w") as archive:
            archive.writestr("meta", meta + b"\nmultiplayer=yes\n")
            archive.writestr("gamestate", state)
        service.observations.update(service.settings(), service.session_id)
        assert get_result(rpc, "events", status=403)["code"] == "multiplayer_locked"


def test_window_feed_orders_scopes_and_recovers_unclean_restart(tmp_path, wire):
    from iag.platform.byoa_window import WindowFeed

    service = fixture(tmp_path)
    call = wire(service)
    bearer = issue(call)["bearer"]
    window_scope = (service.session_id, 0, "")
    other_scope = (service.session_id, 2, "")
    feed = service.byoa.windows
    assert feed.observe(window_scope, ("first",), "2260.01.01", source="player") == 1
    assert feed.observe(window_scope, ("first",), "2260.01.01", source="player") == 1
    assert not feed.close(scope=other_scope, sequence=1)
    # Stale open records after a restart must never become active again.
    restarted = WindowFeed(service.store)
    assert restarted.current(window_scope) is None
    assert restarted.observe(window_scope, ("new",), "2260.01.02", source="ogas") == 3
    assert restarted.close(scope=window_scope, sequence=1) is None
    assert restarted.current(window_scope)[1]["window_seq"] == 3
    restarted.close(scope=window_scope, sequence=3)
    service.store.window_event(other_scope, "window_opened", "2260.01.01", source="player")
    service.store.event(service.session_id, 0, "private", {"sensitive": True})
    with client(call.origin, bearer) as rpc:
        part = get_result(rpc, "events", {"after": 0, "limit": 2})
        assert (part["latest_seq"], part["scanned_through"]) == (4, 2)
        assert [(row["type"], row["window_seq"]) for row in part["events"]] == [
            ("window_opened", 1), ("window_closed", 1),
        ]
        full = get_result(rpc, "events", {"after": 2, "limit": 2})
        assert (full["latest_seq"], full["scanned_through"]) == (4, 4)
        assert [(row["type"], row["window_seq"]) for row in full["events"]] == [
            ("window_opened", 3), ("window_closed", 3),
        ]
