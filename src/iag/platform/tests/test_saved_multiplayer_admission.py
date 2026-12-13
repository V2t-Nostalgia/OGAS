"""Keep the desktop and external Agent seat policies distinct (D-030)."""
import json
import time
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from zipfile import ZIP_DEFLATED, ZipFile

import pytest

from iag.harness.contracts import SubmissionRequest
from iag.platform import campaign_binding
from iag.platform.automatic_planning import PlanningBatch
from iag.platform.automatic_turn import binding_identity
from iag.platform.native_editions import (
    EditionPackage, WINDOWS_454_PROFILE, WINDOWS_454_STAGE_A_PAYLOAD, WINDOWS_460_PROFILE,
    WINDOWS_460_R25_DESKTOP_PAYLOAD, WINDOWS_460_STAGE_A_DESKTOP_PAYLOAD,
)
from iag.platform.session_policy import SessionWriteDenied
from iag.platform.tests.test_automatic_turn import advance, establish
from iag.platform.tests.test_byoa import fixture, issue, live_seat_fixture, wire
from iag.platform.tests.test_campaign_binding import runtime_payload
from iag.platform.tests.test_desktop_execution import desktop_backend, grant, signed_in, launch
from iag.platform.tests.test_launch import install


SEAT_GUARD = {
    "reason": "single_player_confirmed", "session_server_type": "local_single_player",
    "session_machine_count": 0, "live_player_count": 1, "live_country_human_count": 1,
    "live_player_country_id": 0, "live_verified": True,
}


def select_package(service, profile, payload):
    # The stub selects exact package identities, using the production summary parser.
    version, steam_build = profile.removeprefix("stellaris-").split("-windows-steam-")
    package = EditionPackage(Path("."), profile, 0, "", {
        "game": {"version": version, "steam_build": steam_build},
        "status": "adaptation_baseline", "features": [],
        "package": [{"role": role, "sha256": digest} for role, digest in payload.items()],
    }, ("start_research", "move_fleet"))
    selected = package.summary()
    selection = service._session_launch.setdefault("preflight", {}).setdefault("edition_selection", {})
    if "selected" not in selection:
        selection["selected"] = selected
    else:
        # Keep the synthetic composition and its established binding in place.
        selection["selected"]["seat_guard_verification"] = selected.get("seat_guard_verification")
    return selected.get("seat_guard_verification")


def seat_save(f, countries, *, marked=False):
    path = advance(f, 40)
    with ZipFile(path) as archive:
        meta, text = archive.read("meta"), archive.read("gamestate")
    text = text.replace(b'country=0\n\t}\n}', b'country=0\n\t}\n' + b''.join(
        f' {{ name="Seat {i}" country={country} }}\n'.encode()
        for i, country in enumerate(countries[1:], 1)) + b'}', 1)
    with ZipFile(path, "w", ZIP_DEFLATED) as archive:
        archive.writestr("meta", meta + (b"\nmultiplayer=yes\n" if marked else b""))
        archive.writestr("gamestate", text)
    f.service.observe()
    assert f.service.observations.snapshot.index.player_slots() == countries


def request_for(scope, action="start_research", *, instance_id=None):
    return SubmissionRequest(
        intent_id=f"seats-{action}", idempotency_key=f"seats-{action}", session_id=scope["session_id"],
        country_id="0", application_id="economy_governance" if action == "start_research" else "fleet_operations",
        role="economy" if action == "start_research" else "military",
        plan_id="seats-plan", node_id=action, action_type=action,
        arguments={"instance_id": instance_id} if instance_id else {},
    )


def quoted_request(f, scope, action):
    request = request_for(scope, action)
    play = f.service.native_ports.adapters[request.application_id].service(scope["session_id"], 0)
    handle = play.query(action)["instances"][0]["instance_id"]
    return request.model_copy(update={"arguments": {"instance_id": handle}})


@pytest.mark.parametrize("marked", [False, True], ids=["cross_country", "cross_country_marked"])
def test_historical_mp_save_desktop_writes_but_external_agent_is_refused(desktop_backend, monkeypatch, marked):
    f = desktop_backend
    service = f.service
    scope, native = establish(f)
    assert select_package(service, WINDOWS_460_PROFILE, WINDOWS_460_STAGE_A_DESKTOP_PAYLOAD) == "live"
    f.runtime.guard.update(SEAT_GUARD)
    f.call("bridge/automatic-pause", {**scope, "minimum_game_days": 1})
    registration = {"country_id": 0, "label": "Offline fixture", "mode": "empire_governor",
                    "profile": "empire_read"}
    token = f.call("byoa/tokens", registration, status=201)["bearer"]
    seat_save(f, (0, 1), marked=marked)
    assert service.bridge.identity()["verified"]

    f.runtime.paused = True
    assert grant(f, scope, "start_research")["reason"] is None
    assert service.submit(quoted_request(f, scope, "start_research")).accepted
    assert f.runtime.posts == ["start_research"]

    assert f.call("byoa/tokens", registration, status=403)["code"] == "multiplayer_locked"
    external = (
        ("identity", None), ("observation", None), ("tools", None),
        ("quote", {"action_type": "start_research", "target": {}}),
        ("actions", {"request_id": "seat-test", "action_type": "start_research", "instance_id": "sample"}),
        ("receipts/seat-test", None), ("window", None), ("events", None), ("windows/1/complete", {}),
    )
    for suffix, body in external:
        req = Request(f.call.origin + "/api/byoa/v1/" + suffix,
                      data=None if body is None else json.dumps(body).encode("utf8"),
                      headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
        with pytest.raises(HTTPError) as rejected:
            urlopen(req, timeout=10)
        with rejected.value as response:
            assert response.code == 403 and json.load(response)["code"] == "multiplayer_locked"

    f.runtime.paused = False
    turn = service.automatic_turn
    endpoint, session = turn.context(0)
    turn.batch = PlanningBatch(
        "historical-mp", turn.scope(0), service.session_id, 0, service.visible(0),
        None, time.monotonic() + 30, binding_identity(endpoint, session), (),
    )
    monkeypatch.setattr(service, "_automatic_ready", lambda batch: [{"role": "military"}])
    monkeypatch.setattr(turn, "_research_tick", lambda *_args, **_kwargs: ())

    def dispatch(*_args):
        assert native.owned
        assert service.submit(quoted_request(f, scope, "move_fleet")).accepted
        return {}

    monkeypatch.setattr(service, "_dispatch_automatic_review", dispatch)
    native.calls.clear()
    result = f.call("tick", {"run_models": False})
    assert result.get("window", {}).get("phase") == "resumed", (result, service.errors, native.calls)
    assert "pause" in native.calls and "resume" in native.calls
    assert f.runtime.posts == ["start_research", "move_fleet"]


@pytest.mark.parametrize("missing", [
    "session_server_type", "session_machine_count", "live_player_count", "live_country_human_count",
    "live_player_country_id", "live_verified", "seat_group", "guard_country_match", "runtime_country_match",
    "runtime_campaign_source",
])
def test_historical_mp_save_rejects_incomplete_live_proof(desktop_backend, monkeypatch, missing):
    f = desktop_backend
    scope, native = establish(f)
    assert select_package(f.service, WINDOWS_460_PROFILE, WINDOWS_460_STAGE_A_DESKTOP_PAYLOAD) == "live"
    f.runtime.guard.update(SEAT_GUARD)
    seat_save(f, (0, 1))
    service = f.service
    assert service._live_multiplayer_guard(uncached=True)["write_allowed"] is True
    turn = service.automatic_turn
    endpoint, session = turn.context(0)
    turn.batch = PlanningBatch(
        "historical-mp-incomplete", turn.scope(0), service.session_id, 0, service.visible(0),
        None, time.monotonic() + 30, binding_identity(endpoint, session), (),
    )
    monkeypatch.setattr(service, "_automatic_ready", lambda batch: [{"role": "military"}])
    monkeypatch.setattr(turn, "_research_tick", lambda *_args, **_kwargs: ())
    f.runtime.paused = True
    request = quoted_request(f, scope, "start_research")
    if missing == "seat_group":
        for key in SEAT_GUARD.keys() - {"reason"}:
            f.runtime.guard.pop(key)
    elif missing == "guard_country_match":
        f.runtime.guard["live_player_country_id"] = 1
    elif missing == "runtime_country_match":
        monkeypatch.setattr(f.service, "_campaign_probe", lambda _: runtime_payload(
            f.service, save_dir=f.runtime.campaign, date=f.runtime.date, player_country_id=1))
    elif missing == "runtime_campaign_source":
        monkeypatch.setattr(f.service, "_campaign_probe", lambda _: None)
        f.service._campaign_runtime_cache = (0.0, None, None)
        f.service._refresh_campaign_binding(refresh_runtime=True)
        assert f.service._campaign_binding["source"] != campaign_binding.SOURCE_RUNTIME
    else:
        f.runtime.guard.pop(missing)

    native.calls.clear()
    f.runtime.paused = True
    with pytest.raises(SessionWriteDenied):
        f.service.submit(request)
    assert grant(f, scope, "start_research", status=403)["error"]
    f.runtime.paused = False
    tick = f.call("tick", {"run_models": True})
    assert not tick["jobs"] and not f.runtime.posts
    assert not ({"grant", "pause", "resume"} & set(native.calls))


@pytest.mark.parametrize("count", [2, 3])
def test_byoa_same_country_seats_rejected_on_exact_454(tmp_path, wire, monkeypatch, count):
    service = fixture(tmp_path, seats=tuple((f"Seat {i}", 0) for i in range(1, count)))
    guard, _ = live_seat_fixture(service, monkeypatch, pid=928300 + count, guard_changes={"live_verified": False})
    assert select_package(service, WINDOWS_454_PROFILE, WINDOWS_454_STAGE_A_PAYLOAD) == "offline"
    call = wire(service)
    assert issue(call, status=403)["code"] == "multiplayer_locked"
    guard["live_verified"] = True
    assert issue(call, status=403)["code"] == "multiplayer_locked"
    assert select_package(service, WINDOWS_460_PROFILE, WINDOWS_460_STAGE_A_DESKTOP_PAYLOAD) == "live"
    assert issue(call)["token"]["country_id"] == 0


def test_desktop_missing_all_seat_fields_requires_the_declaring_package(desktop_backend):
    f = desktop_backend
    launch(f)
    scope = signed_in(f)
    assert select_package(f.service, WINDOWS_460_PROFILE, WINDOWS_460_R25_DESKTOP_PAYLOAD) is None
    assert grant(f, scope, "start_research")["reason"] is None
    assert f.service.gate.native_guard_snapshot()["write_allowed"] is True
    assert select_package(f.service, WINDOWS_460_PROFILE, WINDOWS_460_STAGE_A_DESKTOP_PAYLOAD) == "live"
    assert f.service.gate.native_guard_snapshot() is None
    assert "inconsistent" in grant(f, scope, "move_fleet", status=403)["error"]
    assert not f.service.gate.autonomy_allowed()
    f.service._session_launch["test_instance"] = True
    with pytest.raises(SessionWriteDenied, match="inconsistent"):
        f.service._managed_controller()
    assert select_package(f.service, WINDOWS_454_PROFILE, WINDOWS_454_STAGE_A_PAYLOAD) == "offline"
    assert "inconsistent" in grant(f, scope, "move_fleet", status=403)["error"]
    f.runtime.guard.update({**SEAT_GUARD, "live_verified": False})
    assert grant(f, scope, "move_fleet")["reason"] is None
    assert not f.runtime.posts
