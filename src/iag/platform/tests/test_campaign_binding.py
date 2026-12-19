"""T-058 & T-070: campaign identity verification (runtime-first + UUID + save fallback) and affirmative write gate."""
import json
import os
import re
import time
import zipfile
from unittest.mock import Mock

import pytest

from iag.platform import campaign_binding
from iag.platform.session_policy import SessionWriteDenied
from iag.platform.tests.test_bridge import fixture
from iag.platform.tests.test_launch import SUCCESS, FakeHost, answer, install, platform  # noqa: F401 - fixture
from iag.stellaris.execution.native_runtime import (
    WINDOWS_454_NATIVE_RUNTIME_BUILD_ID,
    NativeRuntimeClient,
    NativeRuntimeError,
)

BOUND = "3_377233607"
OTHER = "_1474567734"
UUID_A = "d9d35d98-6e2d-4782-afe1-8273f1448c82"
UUID_B = "11111111-2222-4333-8444-555555555555"


def write_save(
    root,
    campaign,
    name,
    *,
    empire="Synthetic Fixture Concord",
    date="2231.04.12",
    mods=None,
    mtime=None,
    galaxy_uuid=None,
):
    meta, gamestate = fixture.build(date, True)
    meta = re.sub(r'(?m)^name="[^"]*"', f'name="{empire}"', meta)
    if mods is not None:
        meta = "mods=\n{\n" + "".join(f'\t"{m}"\n' for m in mods) + "}\n" + meta
    if galaxy_uuid is not None:
        gamestate = (
            f'galaxy=\n{{\n\ttemplate="medium"\n\tname="{galaxy_uuid}"\n\tironman=no\n}}\n'
            + gamestate
        )
    directory = root / campaign
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("meta", meta)
        archive.writestr("gamestate", gamestate)
    if mtime is not None:
        os.utime(path, (mtime, mtime))
    return path


def runtime_payload(
    service,
    *,
    state="in_campaign",
    reason="ok",
    save_dir=BOUND,
    save_dir_source="loaded_path",
    campaign_name="地球联合国 3",
    galaxy_uuid=UUID_A,
    date="2231.04.12",
    ironman=False,
    player_country_id=0,
    player_country_name="United Nations of Earth",
    process_id=None,
    process_start_ticks=None,
):
    proc = (service._session_launch or {}).get("process") or {}
    return {
        "schema": "ogas.campaign_identity.v1",
        "process_id": proc.get("pid") if process_id is None else process_id,
        "process_start_ticks": (
            proc.get("process_creation_time") if process_start_ticks is None else process_start_ticks
        ),
        "state": state,
        "in_campaign": state == "in_campaign",
        "reason": reason,
        "game_started": state == "in_campaign",
        "loaded_from_save": save_dir_source == "loaded_path",
        "has_loaded_save_dir": save_dir_source == "loaded_path",
        "save_dir_source": save_dir_source if state == "in_campaign" else "none",
        "save_dir": save_dir if state == "in_campaign" else "",
        "loaded_save_dir": save_dir if (state == "in_campaign" and save_dir_source == "loaded_path") else "",
        "derived_save_dir": save_dir if state == "in_campaign" else "",
        "campaign_name": campaign_name if state == "in_campaign" else "",
        "galaxy_uuid": galaxy_uuid if state == "in_campaign" else "",
        "ironman": ironman if state == "in_campaign" else None,
        "galaxy_radius_fixed": 45740480 if state == "in_campaign" else None,
        "raw_date": 62808048 if state == "in_campaign" else 0,
        "days": 792002 if state == "in_campaign" else -1,
        "sub_tick": 0,
        "date": date if state == "in_campaign" else "",
        "player_country_id": player_country_id if state == "in_campaign" else None,
        "player_country_name": player_country_name if state == "in_campaign" else "",
    }


def make_single_player_guard(service, *, sticky_locked=False, write_allowed=True, reason="single_player_confirmed"):
    proc = (service._session_launch or {}).get("process") or {}
    guard = {
        "schema": "ogas.multiplayer_guard.v1",
        "process_id": proc.get("pid", 9001),
        "process_start_ticks": proc.get("process_creation_time", "9001"),
        "installed": True,
        "sticky_locked": sticky_locked,
        "write_allowed": write_allowed,
        "reason": reason,
    }
    service.executor.native_status = Mock(
        return_value={
            "single_player": not sticky_locked and write_allowed,
            "authorized": not sticky_locked and write_allowed,
            "authorized_country_ids": [0] if (not sticky_locked and write_allowed) else [],
            "multiplayer_guard": guard,
        }
    )
    return guard


@pytest.fixture
def launched(install, tmp_path, monkeypatch):
    """A native session bound (follow-latest) to campaign BOUND, then a game launched by OGAS.

    Default campaign_probe raises RuntimeError (simulating an unavailable runtime) so save-fallback
    tests exercise the fallback path deterministically; runtime tests replace service._campaign_probe.
    """
    world, _ = install
    saves = tmp_path / "saves"
    write_save(
        saves,
        BOUND,
        "before_launch.sav",
        mods=("A", "Generated"),
        mtime=time.time() - 600,
        galaxy_uuid=UUID_A,
    )
    service = platform(tmp_path, install, FakeHost(world, loader=answer(0, **SUCCESS)))
    # Keep the simulated single-player evidence within one guard sample while
    # exercising campaign changes. Host I/O time is not simulated game time.
    from iag.platform import session_policy
    from types import SimpleNamespace
    monkeypatch.setattr(session_policy, "time", SimpleNamespace(monotonic=lambda: 100.0))
    # FakeHost provides the campaign probe and guard, with no world snapshot pipe.
    monkeypatch.setattr(service, "_sync_live_reader", lambda: None)
    service._campaign_probe = Mock(side_effect=RuntimeError("pipe unavailable in save-fallback fixture"))
    monkeypatch.setattr(service, "connect_game", lambda: {"runtime": "ok"})
    service.save_settings({"save_directory": str(saves / BOUND), "save_path": ""})
    playset = service.playsets.create({"name": "P", "mods": ["local:a.mod", "steam:200"]})
    assert service._run_launch(service.launch_paths(), playset["playset_id"], False, ())["status"] == "launched"
    started = service._session_launch["loader_started_unix"]
    yield service, saves, started
    service.close()


def kinds(service):
    return [event["kind"] for event in service.store.events_after(service.session_id, ())]


# -- Affirmative gate: unverified MUST deny writes (T-070) -----------------------------

def test_before_any_save_unverified_affirmatively_blocks_writes(launched):
    service, _, _ = launched
    make_single_player_guard(service)
    service.tick(run_models=False)
    session = service.status()["session"]
    binding = session["campaign_binding"]
    assert (binding["state"], binding["source"], binding["reason"], binding["bound"]["campaign"]) == (
        "unverified",
        "none",
        "no_save_since_launch",
        BOUND,
    )
    assert service.gate.held() is not None
    assert service.gate.held().startswith("campaign_unverified: no_save_since_launch")
    assert session["write_allowed"] is False
    assert session["reason"].startswith("campaign_unverified:")
    allowed, reason = service.autonomous_domain_allowed(0, "diplomacy_action")
    assert allowed is False and reason.startswith("campaign_unverified:")
    with pytest.raises(SessionWriteDenied, match="^campaign_unverified:"):
        service._require_current_autonomy()
    with pytest.raises(SessionWriteDenied, match="^campaign_unverified:"):
        service.gate.check("game_write", actor_country_id=0)
    assert service.gate.autonomy_allowed() is False
    # Observation and read-only status continue normally.
    assert service.observations.original.parent.name == BOUND
    assert service.observations.snapshot is not None


def test_without_an_ogas_launch_unverified_affirmatively_blocks_writes(install, tmp_path):
    world, _ = install
    saves = tmp_path / "saves"
    write_save(saves, BOUND, "a.sav", galaxy_uuid=UUID_A)
    write_save(saves, OTHER, "b.sav", mtime=time.time() + 5, galaxy_uuid=UUID_B)
    service = platform(tmp_path, install, FakeHost(world))
    try:
        # Even before the first tick, the gate starts affirmatively held.
        assert service.gate.held() is not None
        assert service.gate.held().startswith("campaign_unverified: no_game_launched_by_ogas")
        service.save_settings({"save_directory": str(saves / BOUND), "save_path": ""})
        service.tick(run_models=False)
        binding = service.status()["session"]["campaign_binding"]
        assert (binding["state"], binding["source"], binding["reason"]) == (
            "unverified",
            "none",
            "no_game_launched_by_ogas",
        )
        assert service.gate.held().startswith("campaign_unverified: no_game_launched_by_ogas")
        with pytest.raises(SessionWriteDenied, match="^campaign_unverified:"):
            service.gate.check("game_write", actor_country_id=0)
        # Observation still works without a launch.
        assert service.observations.original.parent.name == BOUND
    finally:
        service.close()


# -- Runtime-first identity verification (T-070) ---------------------------------------

def test_runtime_matching_campaign_confirms_bound_immediately_without_any_save(launched):
    service, _, _ = launched
    make_single_player_guard(service)
    service._campaign_probe = Mock(
        return_value=runtime_payload(service, save_dir=BOUND, galaxy_uuid=UUID_A, date="2231.04.12")
    )
    service.tick(run_models=False)
    session = service.status()["session"]
    binding = session["campaign_binding"]
    assert (binding["state"], binding["source"], binding["reason"]) == ("bound", "runtime", None)
    assert binding["actual"]["campaign"] == BOUND
    assert binding["actual"]["galaxy_uuid"] == UUID_A
    assert binding["actual"]["save_name"] is None
    assert binding["bound"]["galaxy_uuid"] == UUID_A
    assert service.gate.held() is None
    assert session["write_allowed"] is True
    assert service.gate.autonomy_allowed() is True
    service.gate.check("game_write", actor_country_id=0)


def test_runtime_mismatch_blocks_immediately_before_any_save_and_restores_on_switch_back(launched):
    service, _, _ = launched
    make_single_player_guard(service)
    state = {"dir": OTHER, "uuid": UUID_B, "name": "Human Federation", "date": "2200.01.01"}
    service._campaign_probe = lambda _pipe: runtime_payload(
        service,
        save_dir=state["dir"],
        galaxy_uuid=state["uuid"],
        player_country_name=state["name"],
        campaign_name=state["name"],
        date=state["date"],
    )
    service.tick(run_models=False)
    session = service.status()["session"]
    binding = session["campaign_binding"]
    assert (binding["state"], binding["source"], binding["reason"]) == (
        "campaign_mismatch",
        "runtime",
        "campaign_dir_mismatch",
    )
    assert binding["actual"]["campaign"] == OTHER
    assert binding["actual"]["save_name"] is None
    assert binding["actual"]["written_at"] is None
    assert session["write_allowed"] is False
    assert session["reason"].startswith("campaign_mismatch:") and OTHER in session["reason"]
    with pytest.raises(SessionWriteDenied, match="^campaign_mismatch:"):
        service.gate.check("game_write", actor_country_id=0)
    assert kinds(service).count("campaign_mismatch") == 1
    # Repeated ticks on the same mismatched campaign do not spam duplicate events.
    service.tick(run_models=False)
    assert kinds(service).count("campaign_mismatch") == 1

    # Switch back in-game without saving: restored immediately!
    state.update(dir=BOUND, uuid=UUID_A, name="United Nations of Earth", date="2231.04.12")
    service.tick(run_models=False)
    session = service.status()["session"]
    assert session["campaign_binding"]["state"] == "bound"
    assert session["campaign_binding"]["source"] == "runtime"
    assert service.gate.held() is None
    assert session["write_allowed"] is True
    assert kinds(service).count("campaign_binding_restored") == 1


def test_event_history_boundary_precedes_live_delivery_and_survives_pagination(launched, monkeypatch):
    service, _, _ = launched
    def letter(i):
        service.store.event(service.session_id, 0, "diplomacy_inbound", {"mail_id": str(i), "detail": str(i)})
    monkeypatch.setattr(service.bridge, "player_country_id", lambda: 0)
    for i in range(203):
        letter(i)
    last = service.store.latest_event_id()
    monkeypatch.setattr(service.bridge, "_watch_diplomacy", lambda _: letter(203))
    page = service.bridge.events()
    assert page["history_through"] == last > page["latest_seq"]
    monkeypatch.setattr(service.bridge, "_watch_diplomacy", lambda _: None)
    feed = []
    while True:
        feed.extend(e for e in page["events"] if e["kind"] == "diplomacy_inbound")
        if page["latest_seq"] > last:
            break
        after = page["latest_seq"]
        page = service.bridge.events(after)
        assert page["latest_seq"] > after
    assert len(feed) == 204
    assert [e["refs"]["mail_id"] for e in feed if e["seq"] > last] == ["203"]


def test_player_feed_explains_binding_recovery_only_after_confirmation(launched):
    service, _, _ = launched
    old = {"campaign": BOUND, "galaxy_uuid": UUID_A}
    seen = {"campaign": OTHER, "galaxy_uuid": UUID_B, "campaign_name": "Human Federation"}
    mismatch = {"state": "campaign_mismatch", "source": "runtime", "reason": "campaign_dir_mismatch",
                "bound": old, "actual": seen}
    service._update_campaign_binding(mismatch)
    service._update_campaign_binding({
        "state": "unverified", "source": "runtime", "reason": "game_not_in_campaign",
        "bound": old, "actual": None,
    })
    service._update_campaign_binding(mismatch)
    assert service.gate.held() is not None
    assert "campaign_binding_restored" not in kinds(service)
    assert kinds(service).count("campaign_mismatch") == 1
    service._update_campaign_binding({
        "state": "bound", "source": "runtime", "reason": None, "bound": seen, "actual": seen,
    })
    feed = service.bridge.events()["events"]
    mismatch_event = next(row for row in feed if row["kind"] == "campaign_mismatch")
    restored = next(row for row in feed if row["kind"] == "campaign_binding_restored")
    assert mismatch_event["_messages"]["detail"] == {
        "key": "platform.event.campaign_mismatch_runtime", "params": {"actual": "Human Federation", "bound": BOUND},
    }
    detail = restored["_messages"]["detail"]
    assert detail["key"] == "platform.event.campaign_switched"
    assert detail["params"] == {"previous": BOUND, "bound": OTHER, "actual": "Human Federation",
                                "evidence": {"key": "launch.campaign.source_runtime", "params": {}}}
    assert restored["refs"]["route"] == "settings/launch"


def test_same_directory_different_galaxy_uuid_is_campaign_mismatch(launched):
    service, _, _ = launched
    make_single_player_guard(service)
    # Same folder BOUND, but a newly recreated galaxy with a different UUID!
    service._campaign_probe = Mock(
        return_value=runtime_payload(service, save_dir=BOUND, galaxy_uuid=UUID_B, date="2200.01.01")
    )
    service.tick(run_models=False)
    session = service.status()["session"]
    binding = session["campaign_binding"]
    assert (binding["state"], binding["source"], binding["reason"]) == (
        "campaign_mismatch",
        "runtime",
        "galaxy_uuid_mismatch",
    )
    assert binding["bound"]["galaxy_uuid"] == UUID_A
    assert binding["actual"]["galaxy_uuid"] == UUID_B
    assert session["write_allowed"] is False
    assert "galaxy_uuid_mismatch" in session["reason"]
    with pytest.raises(SessionWriteDenied, match="^campaign_mismatch: galaxy_uuid_mismatch"):
        service.gate.check("game_write", actor_country_id=0)


def test_runtime_not_in_campaign_stays_unverified_and_never_falls_back_to_old_save(launched):
    service, saves, started = launched
    make_single_player_guard(service)
    # A valid bound save was already written earlier since launch.
    write_save(
        saves, BOUND, "earlier.sav", date="2231.05.01", mods=("A", "Generated"), mtime=started + 5, galaxy_uuid=UUID_A
    )
    # The player then exited to the main menu; runtime reports not_in_campaign.
    service._campaign_probe = Mock(
        return_value=runtime_payload(service, state="not_in_campaign", reason="game_not_started")
    )
    service.tick(run_models=False)
    session = service.status()["session"]
    binding = session["campaign_binding"]
    assert (binding["state"], binding["source"], binding["reason"]) == (
        "unverified",
        "runtime",
        "game_not_in_campaign",
    )
    assert binding["runtime_reason"] == "game_not_started"
    assert binding["actual"] is None
    assert session["write_allowed"] is False
    assert session["reason"].startswith("campaign_unverified: game_not_in_campaign")
    with pytest.raises(SessionWriteDenied, match="^campaign_unverified: game_not_in_campaign"):
        service.gate.check("game_write", actor_country_id=0)


def test_runtime_unknown_falls_back_to_save_judgement(launched):
    service, saves, started = launched
    make_single_player_guard(service)
    service._campaign_probe = Mock(
        return_value=runtime_payload(service, state="unknown", reason="ironman_flag_inconsistent")
    )
    # 1. No save since launch -> unverified, writes denied.
    service.tick(run_models=False)
    binding = service.status()["session"]["campaign_binding"]
    assert (binding["state"], binding["source"], binding["reason"]) == (
        "unverified",
        "none",
        "no_save_since_launch",
    )
    assert service.gate.held() is not None

    # 2. Bound save written since launch -> bound via save fallback, writes allowed.
    write_save(
        saves,
        BOUND,
        "fallback_ok.sav",
        date="2231.05.01",
        mods=("A", "Generated"),
        mtime=started + 5,
        galaxy_uuid=UUID_A,
    )
    service.tick(run_models=False)
    binding = service.status()["session"]["campaign_binding"]
    assert (binding["state"], binding["source"], binding["actual"]["save_name"]) == (
        "bound",
        "save",
        "fallback_ok.sav",
    )
    assert service.gate.held() is None
    assert service.status()["session"]["write_allowed"] is True

    # 3. Mismatched save written since launch -> campaign_mismatch via save fallback.
    write_save(
        saves,
        OTHER,
        "fallback_other.sav",
        date="2200.01.10",
        mods=("A", "Generated"),
        mtime=started + 10,
        galaxy_uuid=UUID_B,
    )
    service.tick(run_models=False)
    binding = service.status()["session"]["campaign_binding"]
    assert (binding["state"], binding["source"], binding["reason"]) == (
        "campaign_mismatch",
        "save",
        "campaign_dir_mismatch",
    )
    assert service.gate.held().startswith("campaign_mismatch:")


def test_runtime_wrong_process_identity_is_ignored_and_falls_back(launched):
    service, _, _ = launched
    make_single_player_guard(service)
    # Response claims matching BOUND dir, but from a DIFFERENT process ID -> must be rejected!
    service._campaign_probe = Mock(
        return_value=runtime_payload(service, save_dir=BOUND, galaxy_uuid=UUID_A, process_id=999999)
    )
    service.tick(run_models=False)
    binding = service.status()["session"]["campaign_binding"]
    assert (binding["state"], binding["source"], binding["reason"]) == (
        "unverified",
        "none",
        "no_save_since_launch",
    )
    assert service.gate.held().startswith("campaign_unverified:")


def test_current_autonomy_allowed_refreshes_runtime_between_ticks(launched):
    service, _, _ = launched
    make_single_player_guard(service)
    live = {"dir": BOUND, "uuid": UUID_A}
    service._campaign_probe = lambda _pipe: runtime_payload(
        service, save_dir=live["dir"], galaxy_uuid=live["uuid"]
    )
    service.tick(run_models=False)
    assert service._current_autonomy_allowed() is True

    # Player switches campaigns in-game WITHOUT a tick running yet:
    live.update(dir=OTHER, uuid=UUID_B)
    assert service._current_autonomy_allowed() is False
    assert service.status()["session"]["campaign_binding"]["state"] == "campaign_mismatch"
    with pytest.raises(SessionWriteDenied, match="^campaign_mismatch:"):
        service._require_current_autonomy()


def test_multiplayer_sticky_lock_keeps_priority_over_campaign_hold(launched):
    from uuid import uuid4

    service, _, _ = launched
    # Use a unique process identity so global sticky-lock revocations never pollute other tests.
    unique_ticks = str(uuid4().int)
    service._session_launch["process"]["process_creation_time"] = unique_ticks
    guard = make_single_player_guard(
        service, sticky_locked=True, write_allowed=False, reason="multiplayer_host_attempt"
    )
    service.tick(run_models=False)
    service.gate.observe_native_guard(guard)
    status = service.gate.status()
    assert status.sticky_locked is True
    assert status.reason == "multiplayer_host_attempt"
    assert service._autonomy_denial() == "multiplayer_autonomy_unavailable: multiplayer_host_attempt"
    with pytest.raises(SessionWriteDenied, match="multiplayer_host_attempt"):
        service.gate.check("game_write", actor_country_id=0)


# -- T-058 save-based fallback regression tests ----------------------------------------

def test_new_campaign_in_the_game_is_a_campaign_mismatch_that_stops_every_write(launched):
    service, saves, started = launched
    write_save(
        saves,
        OTHER,
        "alpha_new.sav",
        empire="United Nations of Earth",
        date="2200.01.10",
        mods=("A", "Generated"),
        mtime=started + 5,
        galaxy_uuid=UUID_B,
    )
    service.tick(run_models=False)
    session = service.status()["session"]
    binding = session["campaign_binding"]
    assert binding["state"] == "campaign_mismatch"
    assert binding["source"] == "save"
    assert binding["actual"] | {"written_at": None, "save_path": None, "campaign_dir": None} == {
        "campaign": OTHER,
        "campaign_dir": None,
        "save_name": "alpha_new.sav",
        "save_path": None,
        "empire_name": "United Nations of Earth",
        "game_date": "2200.01.10",
        "written_at": None,
        "galaxy_uuid": UUID_B,
    }
    assert binding["bound"]["campaign"] == BOUND
    assert session["write_allowed"] is False and session["reason"].startswith("campaign_mismatch:")
    allowed, reason = service.autonomous_domain_allowed(0, "diplomacy_action")
    assert allowed is False and reason.startswith("campaign_mismatch:") and OTHER in reason
    with pytest.raises(SessionWriteDenied, match="^campaign_mismatch:"):
        service._require_current_autonomy()
    with pytest.raises(SessionWriteDenied, match="^campaign_mismatch:"):
        service.gate.check("game_write", actor_country_id=0)
    assert service.gate.autonomy_allowed() is False
    assert service.observations.original.parent.name == BOUND
    assert kinds(service).count("campaign_mismatch") == 1
    report = session["mod_consistency"]
    assert (report["status"], report["set_evidence"]["campaign"], report["set_evidence"]["save_name"]) == (
        "consistent",
        OTHER,
        "alpha_new.sav",
    )
    service.tick(run_models=False)
    assert kinds(service).count("campaign_mismatch") == 1


def test_saving_the_bound_campaign_again_restores_the_binding(launched):
    service, saves, started = launched
    write_save(
        saves,
        OTHER,
        "alpha_new.sav",
        empire="United Nations of Earth",
        date="2200.01.10",
        mtime=started + 5,
        galaxy_uuid=UUID_B,
    )
    service.tick(run_models=False)
    assert service.gate.held() is not None
    write_save(saves, BOUND, "back_home.sav", date="2231.05.01", mtime=started + 9, galaxy_uuid=UUID_A)
    service.tick(run_models=False)
    binding = service.status()["session"]["campaign_binding"]
    assert (binding["state"], binding["source"], binding["actual"]["save_name"]) == (
        "bound",
        "save",
        "back_home.sav",
    )
    assert service.gate.held() is None
    assert not service.status()["session"]["reason"].startswith("campaign_mismatch")
    assert service.observations.original.name == "back_home.sav"
    assert kinds(service).count("campaign_binding_restored") == 1


def test_newer_save_in_the_bound_campaign_stays_bound(launched):
    service, saves, started = launched
    write_save(
        saves,
        BOUND,
        "same_campaign.sav",
        date="2231.06.01",
        mods=("A",),
        mtime=started + 3,
        galaxy_uuid=UUID_A,
    )
    service.tick(run_models=False)
    session = service.status()["session"]
    assert session["campaign_binding"]["state"] == "bound" and service.gate.held() is None
    assert session["mod_consistency"]["status"] == "inconsistent"
    assert "campaign_mismatch" not in kinds(service)


def test_save_fallback_same_dir_different_galaxy_uuid_is_mismatch(tmp_path):
    bound = tmp_path / BOUND
    save = write_save(tmp_path, BOUND, "recreated.sav", mtime=100, galaxy_uuid=UUID_B)
    res = campaign_binding.binding_state(
        bound, [save], game_started=True, runtime_identity=None, observed_galaxy_uuid=UUID_A
    )
    assert (res["state"], res["source"], res["reason"]) == ("campaign_mismatch", "save", "galaxy_uuid_mismatch")
    assert campaign_binding.denial_reason(res).startswith("campaign_mismatch: galaxy_uuid_mismatch")


def test_a_save_still_being_written_is_skipped_until_readable(tmp_path):
    bound = tmp_path / BOUND
    good = write_save(tmp_path, BOUND, "good.sav", mtime=100, galaxy_uuid=UUID_A)
    partial = tmp_path / OTHER / "partial.sav"
    partial.parent.mkdir()
    partial.write_bytes(b"PK\x03\x04 truncated")
    os.utime(partial, (200, 200))
    saves = campaign_binding.saves_written_since(tmp_path, 50)
    assert saves == [good, partial]
    res = campaign_binding.binding_state(bound, saves, game_started=True, observed_galaxy_uuid=UUID_A)
    assert (res["state"], res["source"]) == ("bound", "save")


def test_bound_directory_matching_is_by_containment(tmp_path):
    root = tmp_path / "save games"
    inner = write_save(root, BOUND, "x.sav", galaxy_uuid=UUID_A)
    assert campaign_binding.inside(inner, root / BOUND)
    assert not campaign_binding.inside(inner, root / (BOUND + "_other"))
    assert campaign_binding.inside(inner, root)
    # Runtime matching also treats whole save root as containing any campaign subdir.
    rt = {
        "schema": "ogas.campaign_identity.v1",
        "state": "in_campaign",
        "save_dir": BOUND,
        "galaxy_uuid": UUID_A,
    }
    assert campaign_binding.binding_state(root, [], game_started=True, runtime_identity=rt)["state"] == "bound"
    # Unsafe runtime dir paths are rejected (never treated as matching).
    bad_rt = {**rt, "save_dir": "../" + BOUND}
    res = campaign_binding.binding_state(root / BOUND, [], game_started=True, runtime_identity=bad_rt)
    assert res["state"] == "unverified"


def test_native_runtime_client_inspect_campaign_identity_protocol(monkeypatch):
    client = NativeRuntimeClient(r"\\.\pipe\test")
    payload = {
        "schema": "ogas.campaign_identity.v1",
        "process_id": 1234,
        "process_start_ticks": "987654321",
        "state": "in_campaign",
        "in_campaign": True,
        "reason": "ok",
        "save_dir_source": "loaded_path",
        "save_dir": "p0",
        "galaxy_uuid": UUID_A,
        "date": "2200.01.03",
    }

    def fake_exchange(wire_bytes):
        fields = wire_bytes.decode("ascii").rstrip("\n").split("\t")
        assert fields[0] == "IAG1" and fields[2] == "inspect_campaign_identity" and fields[3] == "0"
        return "\t".join(
            (
                "IAG1",
                fields[1],
                "inspect_campaign_identity",
                "confirmed",
                WINDOWS_454_NATIVE_RUNTIME_BUILD_ID,
                "0",
                json.dumps(payload),
                "campaign_identity",
            )
        )

    monkeypatch.setattr(client, "_exchange", fake_exchange)
    assert client.inspect_campaign_identity() == payload

    def bad_schema(wire_bytes):
        fields = wire_bytes.decode("ascii").rstrip("\n").split("\t")
        return "\t".join(
            (
                "IAG1",
                fields[1],
                "inspect_campaign_identity",
                "confirmed",
                WINDOWS_454_NATIVE_RUNTIME_BUILD_ID,
                "0",
                json.dumps({"schema": "wrong.v1"}),
                "campaign_identity",
            )
        )

    monkeypatch.setattr(client, "_exchange", bad_schema)
    with pytest.raises(NativeRuntimeError, match="schema mismatch"):
        client.inspect_campaign_identity()
