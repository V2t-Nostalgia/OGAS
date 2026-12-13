"""The normal paused window obtains a fresh engine save, not a looser date gate."""
from pathlib import Path
from types import SimpleNamespace as S
from zipfile import ZipFile
import pytest

from iag.platform.automatic_snapshot import capture_department_snapshot, ensure_department_snapshot

UUID = "729ed398-dc66-4553-87e9-3faceca1720f"

def fixture(tmp_path, *, fixed=False):
    calls = []
    state = {"game_date":"2255.01.06", "paused":True, "save_in_progress":False,
             "observation_save_supported":True}
    config = {"save_directory":str(tmp_path), "save_path":str(tmp_path/"old.sav") if fixed else ""}
    observations = S(game_date="2255.01.01", original=tmp_path/"old.sav",
                     snapshot=S(identity=S(sha256="old")))
    selected = {}
    owned = {}
    def capture(**kw):
        calls.append("capture")
        selected["path"] = tmp_path/("ogas_"+kw["request_id"]+".sav")
        with ZipFile(selected["path"], "w") as z:
            z.writestr("meta", 'date="2255.01.06"\ngalaxy_uuid="'+UUID+'"\n')
            z.writestr("gamestate", 'galaxy=\n{\n name="'+UUID+'"\n}\n')
        state["save_in_progress"] = True
        return {"name":selected["path"].stem, "game_date":state["game_date"], "galaxy_uuid":UUID}
    def transport(*_):
        calls.append("status_saving" if state["save_in_progress"] else "status_idle")
        result = dict(state)
        state["save_in_progress"] = False
        return "confirmed", "", result
    def observe():
        assert state["save_in_progress"] is False
        calls.append("observe")
        observations.original = selected["path"]
        observations.game_date = state["game_date"]
        observations.snapshot.identity.sha256 = "fresh"
    service = S(execution_config=lambda _:{"allowed_actions":["build_ship"]},
        observations=observations, settings=lambda:dict(config),
        store=S(event=lambda *_:calls.append("event"),
                get=lambda bucket, scope: owned.get((bucket, scope)),
                put=lambda bucket, scope, value: owned.__setitem__((bucket, scope), value)),
        executor=S(native_client=lambda:S(capture_observation_save=capture)),
        _observed_galaxy_uuid=lambda:UUID, observe=observe,
        save_settings=lambda patch:config.update(patch),
        _poll_session=lambda:calls.append("poll"))
    batch = S(session_id="session", country=0)
    session = {"country_id":0,"world_identity":10,"instance_id":20,"token":"a"*64}
    return service, batch, session, transport, calls, state, config

@pytest.mark.parametrize("fixed", [False,True])
def test_stale_ship_baseline_waits_for_completed_same_campaign_save(tmp_path, fixed):
    service, batch, session, transport, calls, state, config = fixture(tmp_path, fixed=fixed)
    result = ensure_department_snapshot(service,batch,"pipe",session,transport)
    assert result["state"] == "captured"
    assert service.observations.game_date == "2255.01.06"
    assert calls.index("status_saving") < calls.index("observe") < calls.index("poll")
    assert len([x for x in calls if x == "capture"]) == 1
    assert (config["save_path"] == result["path"]) is fixed
    assert config["save_directory"] == str(tmp_path)

def test_same_day_and_live_legacy_actions_do_not_write_an_extra_save(tmp_path):
    service,batch,session,transport,calls,state,_ = fixture(tmp_path)
    service.observations.game_date = state["game_date"]
    assert ensure_department_snapshot(service,batch,"pipe",session,transport)["state"] == "same_date"
    assert "capture" not in calls
    service.execution_config=lambda _:{"allowed_actions":["start_research","build_building","move_fleet"]}
    calls.clear()
    assert ensure_department_snapshot(service,batch,"pipe",session,transport)["state"] == "not_required"
    assert not calls

@pytest.mark.parametrize("field,value", [("paused",False),("save_in_progress",True),("save_in_progress",None)])
def test_unconfirmed_pause_or_save_state_never_starts_capture(tmp_path,field,value):
    service,batch,session,transport,calls,state,_ = fixture(tmp_path)
    state[field] = value
    with pytest.raises(RuntimeError):
        ensure_department_snapshot(service,batch,"pipe",session,transport)
    assert "capture" not in calls

def test_adapter_without_capture_keeps_existing_strict_quote_gate(tmp_path):
    service,batch,session,transport,calls,state,_ = fixture(tmp_path)
    state["observation_save_supported"] = False
    result = ensure_department_snapshot(service,batch,"pipe",session,transport)
    assert result == {"state":"unavailable","reason":"adapter_without_observation_save"}
    assert "capture" not in calls and service.observations.game_date == "2255.01.01"


def test_explicit_refresh_replaces_only_prior_owned_capture(tmp_path):
    service, batch, session, transport, calls, state, _ = fixture(tmp_path)
    player_save = tmp_path / "manual.sav"
    monthly = tmp_path / "autosave_2255.01.01.sav"
    player_save.touch()
    monthly.touch()
    first = ensure_department_snapshot(service, batch, "pipe", session, transport)
    assert Path(first["path"]).is_file()
    again = capture_department_snapshot(service, batch, "pipe", session, transport, force=True)
    assert len([x for x in calls if x == "capture"]) == 2
    assert not Path(first["path"]).exists()
    assert Path(again["path"]).is_file()
    assert player_save.is_file() and monthly.is_file()


def test_managed_research_gets_todays_save_with_no_player_grant(tmp_path):
    service, batch, session, transport, calls, state, _ = fixture(tmp_path)
    session["decision_actor_identity"] = [1, 2, 3]
    batch.country = 1
    service.execution_config = lambda c: {"allowed_actions": ["start_research"] if c == 1 else []}
    result = ensure_department_snapshot(service, batch, "pipe", session, transport)
    assert result["state"] == "captured"
    assert result["game_date"] == service.observations.game_date == "2255.01.06"
    assert calls.count("capture") == 1
