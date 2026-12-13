from contextlib import closing, nullcontext
from datetime import UTC, datetime
from http.client import HTTPConnection
import json
from pathlib import Path
from threading import Thread
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
import zipfile

import pytest

from apps.platform_backend.__main__ import make_server
from iag.platform.byoa import MANAGEMENT, NAMESPACE, READ_RATE
from iag.platform.campaign_binding import BOUND, RUNTIME_SCHEMA, SOURCE_RUNTIME
from iag.platform.service import PlatformService
from iag.platform.tests.test_bridge import write_fixture


def fixture(tmp_path, *, multiplayer=False, coop=False, seats=()):
    save = write_fixture(tmp_path / "save")
    if multiplayer or coop or seats:
        with zipfile.ZipFile(save) as archive:
            meta, gamestate = archive.read("meta"), archive.read("gamestate")
        if coop:
            gamestate = gamestate.replace(b"country=0", b"country=0 } { name=second country=0", 1)
        if seats:
            suffix = "".join(f' }} {{ name="{name}" country={country}' for name, country in seats).encode("utf-8")
            gamestate = gamestate.replace(b"country=0", b"country=0" + suffix, 1)
        gamestate += b'\ngalaxy={\n name="seat-test-galaxy"\n}\n'
        with zipfile.ZipFile(save, "w") as archive:
            archive.writestr("meta", meta + (b"\nmultiplayer=yes\n" if multiplayer else b""))
            archive.writestr("gamestate", gamestate)
    service = PlatformService(tmp_path / "data", read_only_planning=True)
    service.bridge.inspect({"save_path": str(save), "follow_latest": False})
    service.bridge.confirm({"country_id": 0})
    return service


@pytest.fixture
def wire():
    running = []

    def start(service):
        server, desktop = make_server(service)
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        thread.start()
        running.append((server, thread, service))

        def call(path, bearer=desktop, *, method=None, body=None, status=200):
            req = Request(f"http://127.0.0.1:{server.server_port}{path}",
                          method=method, data=json.dumps(body).encode() if body is not None else None,
                          headers={"Authorization": "Bearer " + bearer, "Content-Type": "application/json"})
            try:
                with urlopen(req, timeout=10) as response:
                    code, payload = response.status, json.load(response)
            except HTTPError as error:
                with error:
                    code, payload = error.code, json.load(error)
            assert code == status, (path, code, payload.get("error"))
            return payload

        call.origin = f"http://127.0.0.1:{server.server_port}"
        return call

    yield start
    for server, thread, service in running:
        server.shutdown()
        thread.join()
        server.server_close()
        service.close()


def issue(call, profile="empire_read", *, status=201, **fields):
    return call(MANAGEMENT, body={"country_id": 0, "label": "Offline test", "mode": "empire_governor",
                                  "profile": profile, **fields}, status=status)


def test_byoa_route_isolation_and_read_only_scope(tmp_path, wire):
    service = fixture(tmp_path)
    call = wire(service)
    assert call("/api/byoa/v1/identity", status=401)["code"] == "invalid_external_token"
    issued = issue(call)
    token, token_id = issued["bearer"], issued["token"]["token_id"]
    listed = call(MANAGEMENT)["tokens"]
    assert listed == [issued["token"]]
    assert set(service.store.get(NAMESPACE, token_id)) - set(listed[0]) == {
        "digest", "confirmed_snapshot_id", "galaxy_uuid",
    }
    assert token not in json.dumps(service.store.items(NAMESPACE))
    for path, method in (("/api/platform/launch", "POST"), ("/api/platform/settings", "GET"),
                         ("/api/platform/bridge/automatic-pause", "POST"),
                         ("/api/platform/modules", "POST"), ("/internal/prepare-shutdown", "POST"),
                         (MANAGEMENT, "GET"), (MANAGEMENT + "/" + token_id, "DELETE")):
        call(path, token, method=method, status=401)
    scope = call("/api/byoa/v1/identity", token)
    assert scope["country_id"] == 0 and scope["submission_enabled"] is False
    observation = call("/api/byoa/v1/observation", token)
    assert observation["visibility"] == "owned_country_and_observed_contacts"
    assert observation["policy"]["economic_overview"] == "evidence_summary"
    assert call("/api/byoa/v1/observation?country_id=1&section=economy", token,
                status=403)["code"] == "country_outside_binding"
    assert call("/api/byoa/v1/observation?section=countries", token,
                status=403)["code"] == "omniscient_profile_required"
    tools = call("/api/byoa/v1/tools", token)
    assert {row["name"] for row in tools["tools"] if not row["read_only"]} == {"window_complete"}
    assert not any(row["submission_enabled"] for row in tools["actions"])
    assert call("/api/byoa/v1/quote", token, body={"action_type": "start_research", "target": {}}
                )["reason"] == "current_native_quote_unavailable"
    assert call("/api/byoa/v1/quote", token, body={"action_type": "start_research", "target": {"country_id": 1}},
                status=403)["code"] == "quote_actor_supplied"
    assert call("/api/byoa/v1/actions", token, body={"request_id": "intent-1", "action_type": "start_research",
                                                     "instance_id": "instance"}, status=403
                )["code"] == "submit_actions_profile_required"
    assert not service.store.executions(service.session_id)
    assert call(MANAGEMENT + "/" + token_id, method="DELETE")["token"]["revoked_at"]
    assert call("/api/byoa/v1/observation", token, status=401)["code"] == "invalid_external_token"


def test_byoa_advertises_connection_close_even_to_keepalive_clients(tmp_path, wire):
    call = wire(fixture(tmp_path))
    token = issue(call)["bearer"]
    with closing(HTTPConnection(urlsplit(call.origin).netloc, timeout=5)) as connection:
        connection.request("GET", "/api/byoa/v1/identity", headers={
            "Authorization": "Bearer " + token,
            "Connection": "keep-alive",
        })
        with connection.getresponse() as response:
            assert response.status == 200
            assert response.getheader("Connection") == "close"
            assert json.load(response)["country_id"] == 0


def test_omniscient_is_separate_and_ironman_blocks_existing_token(tmp_path, wire):
    normal = fixture(tmp_path / "normal")
    call = wire(normal)
    token = issue(call, "omniscient_read")["bearer"]
    listing = call("/api/byoa/v1/observation?section=countries&limit=1", token)
    assert listing["data"]["items"] and listing["visibility"] == "omniscient"
    own = normal.observations.snapshot.path
    with zipfile.ZipFile(own) as archive:
        meta, game = archive.read("meta"), archive.read("gamestate")
    later = normal.observations.original
    with zipfile.ZipFile(later, "w") as archive:
        archive.writestr("meta", meta + b"\nironman=yes\n")
        archive.writestr("gamestate", game)
    normal.observations.update(normal.settings(), normal.session_id)
    assert call("/api/byoa/v1/identity", token, status=403)["code"] == "omniscient_unavailable_in_ironman"
    assert issue(call, "omniscient_read", status=403)["code"] == "omniscient_unavailable_in_ironman"
    assert call("/api/byoa/v1/observation", issue(call)["bearer"])["country_id"] == 0


def test_multiplayer_revokes_data_access_without_preventing_desktop_revocation(tmp_path, wire):
    service = fixture(tmp_path)
    call = wire(service)
    tokens = [issue(call, profile) for profile in ("empire_read", "omniscient_read")]
    service.gate.observe_native_guard({
        "schema": "ogas.multiplayer_guard.v1", "process_id": 456789, "process_start_ticks": "789",
        "installed": True, "sticky_locked": True, "write_allowed": False, "reason": "fixture_peer_join",
    })
    assert issue(call, status=403)["code"] == "multiplayer_locked"
    for issued in tokens:
        token = issued["bearer"]
        for path in ("identity", "observation", "tools", "quote", "actions"):
            assert call("/api/byoa/v1/" + path, token, status=403)["code"] == "multiplayer_locked"
        call(MANAGEMENT + "/" + issued["token"]["token_id"], method="DELETE")


def live_seat_fixture(service, monkeypatch, *, pid, seats=True, guard_changes=None, campaign_changes=None):
    process = {"process_id": pid, "process_start_ticks": "100"}
    guard = {"schema": "ogas.multiplayer_guard.v1", **process, "installed": True,
             "write_allowed": True, "sticky_locked": False, "reason": "single_player_confirmed"}
    if seats:
        guard.update(session_server_type="local_single_player", session_machine_count=0,
                     live_player_count=1, live_country_human_count=1, live_player_country_id=0,
                     live_verified=True)
    guard.update(guard_changes or {})
    campaign = {"schema": RUNTIME_SCHEMA, **process, "state": "in_campaign", "ironman": False,
                "galaxy_uuid": "seat-test-galaxy", "player_country_id": 0}
    campaign.update(campaign_changes or {})
    monkeypatch.setattr(service, "_session_launch", {
        "status": "launched", "pipe": "fixture", "process": {"pid": pid, "process_creation_time": "100"},
    })
    monkeypatch.setattr(service, "_campaign_binding", {"state": BOUND, "source": SOURCE_RUNTIME})
    monkeypatch.setattr(service, "_guard_probe", lambda pipe: guard)
    monkeypatch.setattr(service, "_campaign_probe", lambda pipe: campaign)
    return guard, campaign


@pytest.mark.parametrize("seats", [(("unknown", 0),),
                                   (("Other", 0), ("Third", 0))])
def test_live_bound_same_country_historical_seats(tmp_path, wire, monkeypatch, seats):
    service = fixture(tmp_path, seats=seats)
    assert service.observations.snapshot.index.player_slots() == (0,) * (1 + len(seats))
    live_seat_fixture(service, monkeypatch, pid=928000 + len(seats))
    call = wire(service)
    token = issue(call)["bearer"]
    assert call("/api/byoa/v1/identity", token)["country_id"] == 0


@pytest.mark.parametrize(("seats", "multiplayer"), [
    ((("Second", 1),), False), ((("unknown", 1),), False),
    ((("unknown", 0),), True),
])
def test_live_guard_does_not_override_positive_save_multiplayer(tmp_path, wire, monkeypatch, seats, multiplayer):
    service = fixture(tmp_path, seats=seats, multiplayer=multiplayer)
    live_seat_fixture(service, monkeypatch, pid=928010)
    monkeypatch.setattr(service, "_guard_probe", lambda pipe: pytest.fail("hard save veto must come first"))
    assert issue(wire(service), status=403)["code"] == "multiplayer_locked"


@pytest.mark.parametrize(("pid", "changes"), list(enumerate([
    None,
    {"session_server_type": "network_host"}, {"session_server_type": "network_client"},
    {"session_machine_count": 1}, {"live_country_human_count": 2},
    {"live_player_count": 2}, {"live_player_country_id": 1},
    {"live_player_count": True}, {"session_machine_count": False},
    {"live_country_human_count": None}, {"live_verified": None}, {"live_verified": False},
    {"write_allowed": False}, {"sticky_locked": True, "write_allowed": False},
    {"process_start_ticks": "101"},
], start=928020)))
def test_same_country_requires_complete_matching_live_guard(tmp_path, wire, monkeypatch, pid, changes):
    service = fixture(tmp_path, seats=(("Other", 0),))
    live_seat_fixture(service, monkeypatch, pid=pid, seats=changes is not None, guard_changes=changes)
    assert issue(wire(service), status=403)["code"] == "multiplayer_locked"


@pytest.mark.parametrize("changes", [
    {"galaxy_uuid": "another"}, {"player_country_id": 1},
    {"process_id": 1}, {"state": "title_screen"},
])
def test_same_country_requires_current_runtime_campaign(tmp_path, wire, monkeypatch, changes):
    service = fixture(tmp_path, seats=(("Other", 0),))
    live_seat_fixture(service, monkeypatch, pid=928040, campaign_changes=changes)
    assert issue(wire(service), status=403)["code"] == "campaign_identity_unconfirmed"


def test_warm_guard_and_campaign_caches_never_admit_same_country_seats(tmp_path, wire, monkeypatch):
    service = fixture(tmp_path, seats=(("Other", 0),))
    guard, campaign = live_seat_fixture(service, monkeypatch, pid=928041)
    call = wire(service)
    token = issue(call)["bearer"]
    assert service.gate.native_guard_age() < 2.5
    campaign["galaxy_uuid"] = "another"
    assert call("/api/byoa/v1/identity", token, status=403)["code"] == "campaign_identity_unconfirmed"
    campaign["galaxy_uuid"] = "seat-test-galaxy"
    guard.update(write_allowed=False, sticky_locked=True, reason="multiplayer_lobby_observed")
    assert call("/api/byoa/v1/identity", token, status=403)["code"] == "multiplayer_locked"


def test_pipe_disconnect_cannot_use_cached_same_country_permission(tmp_path, wire, monkeypatch):
    service = fixture(tmp_path, seats=(("Other", 0),))
    live_seat_fixture(service, monkeypatch, pid=928042)
    call = wire(service)
    token = issue(call)["bearer"]

    def disconnected(pipe):
        raise OSError("fixture native pipe disconnected")

    monkeypatch.setattr(service, "_guard_probe", disconnected)
    assert call("/api/byoa/v1/identity", token, status=403)["code"] == "multiplayer_locked"


def test_save_multiplayer_blocks_new_tokens(tmp_path, wire):
    call = wire(fixture(tmp_path, multiplayer=True))
    assert issue(call, status=403)["code"] == "multiplayer_locked"


def test_same_country_coop_slots_are_multiplayer(tmp_path, wire):
    service = fixture(tmp_path, coop=True)
    assert service.observations.snapshot.index.player_slots() == (0, 0)
    assert issue(wire(service), status=403)["code"] == "multiplayer_locked"


def test_scope_rate_and_expiration(tmp_path, wire):
    service = fixture(tmp_path)
    call = wire(service)
    assert issue(call, country_id=1, status=403)["code"] == "country_outside_binding"
    assert issue(call, department="economy", status=400)["code"] == "department_requires_delegate_mode"
    token = issue(call, mode="department_delegate", department="economy")
    bearer = token["bearer"]
    assert call("/api/byoa/v1/observation?section=military", bearer,
                status=403)["code"] == "outside_department_scope"
    for _ in range(READ_RATE - 1):
        call("/api/byoa/v1/identity", bearer)
    assert call("/api/byoa/v1/identity", bearer, status=429)["code"] == "external_rate_limited"
    token_id = token["token"]["token_id"]
    record = service.store.get(NAMESPACE, token_id)
    service.store.put(NAMESPACE, token_id, {**record, "expires_at": datetime.now(UTC).isoformat()})
    call("/api/byoa/v1/identity", bearer, status=401)


def test_byoa_native_quote_uses_bound_actor_and_never_toggles_pause(monkeypatch):
    from iag.applications import native_discovery
    from iag.platform.native_ports import NativePorts

    def fail():
        pytest.fail("external quote must not pause or resume")

    operator = SimpleNamespace(pause=fail, resume=fail, close=lambda: None)
    provider = SimpleNamespace(_operator=None, operator_factory=lambda *args: operator,
                               using_operator=lambda _: nullcontext(), context={}, sdk={},
                               output=Path("quotes"), native_suspended=False,
                               world=SimpleNamespace(invalidate_observations=lambda: None, context={}))
    frame = {"paused": False, "game_date": "2260.01.01"}
    play = SimpleNamespace(provider=provider, client=None, _frame=lambda: frame)
    bound = []

    def service(session, country):
        bound.append((session, country))
        return play

    def query(selected, *, action_type, target, allow_pause):
        assert selected is play and allow_pause is False
        with native_discovery._window(selected, allow_pause=allow_pause):
            return {"status": "native_valid", "instances": [
                {"instance_id": "public-handle", "parameters": target,
                 "evidence_tier": "native_valid", "native_validation": "private"},
            ]}

    monkeypatch.setattr(native_discovery, "query_native_actions", query)
    ports = NativePorts([SimpleNamespace(application_id="economy_governance", service=service)])
    target = {"technology_id": "tech_test"}
    args = ("campaign", 0, "economy_governance", "start_research", target)
    assert ports.external_quote(*args)["reason"] == "game_not_paused"
    frame["paused"] = True
    result = ports.external_quote(*args)
    assert bound == [("campaign", 0), ("campaign", 0)]
    assert result["instances"] == [{"instance_id": "public-handle", "parameters": target,
                                    "evidence_tier": "native_valid"}]
