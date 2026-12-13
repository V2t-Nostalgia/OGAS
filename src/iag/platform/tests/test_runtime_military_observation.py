"""Runtime reader doubles; save facts are deliberately dated and UNKNOWN."""

from copy import deepcopy
import json
from types import SimpleNamespace

import pytest

from iag.military.tests.support import observation
from iag.platform.runtime_military_observation import (
    fleet_quote_source,
    observe_runtime_military,
    read_native_fleets,
    windows_fleet_decoder,
)
from iag.stellaris.execution.native_sdk import catalog_fingerprint


def test_package_member_registry_is_tied_to_build_and_fingerprint(tmp_path):
    path = tmp_path / "windows_sdk.json"
    sdk = {"build_id": "win", "platform": "windows-x64", "commands": [],
           "token_name_source": "current_matching_windows_token_registry",
           "native_object_query_tokens": {"123": "movement_manager"}}
    expected = catalog_fingerprint(sdk)
    with pytest.raises(ValueError, match="sdk_missing"):
        windows_fleet_decoder(path, "win", expected)
    path.write_text(json.dumps(sdk), encoding="utf-8")
    decoder = windows_fleet_decoder(path, "win", expected)
    assert decoder.names[123] == "movement_manager"
    assert decoder.sdk_fingerprint == expected
    for build, fingerprint in [("other", expected), ("win", "0" * 64)]:
        with pytest.raises(ValueError, match="sdk_mismatch"):
            windows_fleet_decoder(path, build, fingerprint)


def inputs():
    saved = observation(game_date="2200.01.01")
    row = saved["domains"]["military"]["fleets"][0]
    row["callable_capabilities"] = {"move": None, "attack": None}
    frame = {
        "build_id": "test-462",
        "sdk_fingerprint": "a" * 64,
        "world_identity": 71,
        "instance_id": 81,
        "country_id": 0,
        "player_country_id": 0,
        "game_date": "2201.01.01",
        "native_game_date": 100,
        "paused": True,
        "authorized": True,
        "single_player": True,
    }
    read = {
        "status": "native_observation",
        "frame": dict(frame),
        "fleets": [
            {
                "fleet_id": f["fleet_id"],
                "owner_country_id": 0,
                "movement": {
                    "current_system_id": 21,
                    "target_system_id": None,
                    "state": "move_idle",
                },
            }
            for f in saved["domains"]["military"]["fleets"]
        ],
        "evidence": {"test_double": True},
    }
    return saved, frame, read


def test_current_position_merges_without_relabelling_saved_facts_or_unknown():
    saved, frame, read = inputs()
    original = deepcopy(saved)
    records = []
    frame["token"] = "test-token-must-not-persist"
    out = observe_runtime_military(
        saved, frame=frame, read_fleets=lambda _: read, sink=records.append
    )
    assert saved == original
    assert out["game_date"] == "2201.01.01"
    domain = out["domains"]["military"]
    row = domain["fleets"][0]
    assert row["movement"]["current_system_id"] == 21
    assert row["callable_capabilities"]["move"] is None
    assert domain["fact_sources"]["10"]["military_power"]["game_date"] == "2200.01.01"
    assert domain["fact_sources"]["10"]["movement"]["source"] == "native_runtime"
    assert domain["runtime_observation"]["saved_source"]["game_date"] == "2200.01.01"
    assert records[0]["native_read"]["evidence"] == {"test_double": True}
    assert "test-token-must-not-persist" not in repr(records)
    assert "native_read" not in out
    assert (
        fleet_quote_source(out)["runtime_observation"]["status"] == "native_observation"
    )


@pytest.mark.parametrize(
    "fault,reason",
    [
        ("absent", "runtime_military_reader_unavailable"),
        ("denied", "runtime_military_authorized_single_player_pause_required"),
        ("actor", "runtime_military_actor_mismatch"),
        ("frame", "runtime_military_reader_frame_mismatch"),
        ("owner", "runtime_military_fleet_actor_mismatch"),
        ("partial", "runtime_military_reader_missing_movement_fields"),
    ],
)
def test_fallback_is_dated_specific_and_atomic(fault, reason):
    saved, frame, read = inputs()
    reader = lambda _: read
    if fault == "absent":
        reader = None
    elif fault == "denied":
        frame["authorized"] = False
    elif fault == "actor":
        frame["country_id"] = 1
    elif fault == "frame":
        read["frame"]["native_game_date"] += 1
    elif fault == "owner":
        read["fleets"][-1]["owner_country_id"] = 1
    else:
        del read["fleets"][-1]["movement"]["state"]
    records = []
    out = observe_runtime_military(
        saved, frame=frame, read_fleets=reader, sink=records.append
    )
    domain = out["domains"]["military"]
    assert domain["runtime_observation"]["reason"] == reason
    assert domain["fleets"] == saved["domains"]["military"]["fleets"]
    assert domain["fact_sources"]["10"]["movement"]["source"] == "save"
    assert domain["fact_sources"]["10"]["movement"]["game_date"] == "2200.01.01"
    assert len(records) == 1


def test_already_synchronized_header_keeps_original_saved_fleet_date():
    saved, frame, _ = inputs()
    saved["saved_source"] = {
        "source": "save",
        "snapshot_id": saved["snapshot_id"],
        "game_date": saved["game_date"],
    }
    saved["game_date"] = frame["game_date"]
    out = observe_runtime_military(
        saved, frame=frame, read_fleets=None, sink=lambda _: None
    )
    domain = out["domains"]["military"]
    assert domain["runtime_observation"]["saved_source"]["game_date"] == "2200.01.01"
    assert domain["fact_sources"]["10"]["movement"]["game_date"] == "2200.01.01"


def test_missing_public_export_never_invokes_client():
    _, frame, _ = inputs()
    catalog = SimpleNamespace(
        build_id=frame["build_id"],
        sdk_fingerprint=frame["sdk_fingerprint"],
        instance_id=81,
        native_object_query_types=(),
    )
    result = read_native_fleets(
        object(), catalog=catalog, context={}, frame=frame, fleet_ids=(10,), sdk={}
    )
    assert (
        result["reason"]
        == "runtime_military_reader_missing_CFleet_serialization_export"
    )


def test_reader_uses_existing_frozen_read_only_batch_and_labelled_sdk_members(
    monkeypatch,
):
    _, frame, _ = inputs()

    def member(key_name, kind, **kw):
        return {"key": {"name": key_name}, "value": {"kind": kind, **kw}}

    members = [
        member(
            "movement_manager",
            "scope",
            entries=[
                member(
                    "coordinate",
                    "scope",
                    entries=[member("origin", "integer_bits", value_uint=21)],
                ),
                member("state", "token", name="move_idle"),
            ],
        )
    ]
    monkeypatch.setattr(
        "iag.platform.runtime_military_observation.decode_native_members",
        lambda *args: {"content": [{"members": members}]},
    )
    calls = []
    state = SimpleNamespace(
        reference=10,
        qualified_accessors=[SimpleNamespace(accessor="owner_ref", value=0)],
    )
    batch = SimpleNamespace(
        completed_count=1,
        world_identity=71,
        instance_id=81,
        actor_country_id=0,
        game_date=100,
        sdk_fingerprint=frame["sdk_fingerprint"],
        objects=[state],
        model_dump=lambda **_: {"test_double": True},
    )

    grants = []

    def inspect(**kw):
        assert len(grants) == 1
        for key in ("country_id", "catalog", "expected_world", "expected_date", "token"):
            assert grants[0][key] == kw[key]
        assert grants[0]["controller_country_id"] == frame["player_country_id"]
        calls.append(kw)
        return batch

    catalog = SimpleNamespace(
        build_id=frame["build_id"],
        sdk_fingerprint=frame["sdk_fingerprint"],
        instance_id=81,
        native_object_query_types=("CFleet",),
        native_object_query_max_bytes=16384,
        native_object_frozen_time_budget_us=2000000,
    )
    result = read_native_fleets(
        SimpleNamespace(bind_native_read=lambda **kw: grants.append(kw), inspect_native_objects=inspect),
        catalog=catalog,
        context={"token": "test-private"},
        frame=frame,
        fleet_ids=(10,),
        sdk={},
    )
    assert result["status"] == "native_observation"
    assert result["fleets"][0]["movement"] == {
        "current_system_id": 21,
        "target_system_id": None,
        "state": "move_idle",
    }
    assert calls[0]["authorization"] == "read_only"
    assert calls[0]["frozen"] is True
    assert calls[0]["time_budget_us"] == catalog.native_object_frozen_time_budget_us
    assert calls[0]["expected_date"] == 100
    assert calls[0]["objects"] == (("CFleet", 10),)


def test_read_grant_refused_never_inspects_objects():
    _, frame, _ = inputs()
    catalog = SimpleNamespace(build_id=frame["build_id"], sdk_fingerprint=frame["sdk_fingerprint"],
                              instance_id=frame["instance_id"], native_object_query_types=("CFleet",))

    def refuse(**kwargs):
        raise RuntimeError("native_read_grant_mismatch")

    result = read_native_fleets(SimpleNamespace(bind_native_read=refuse), catalog=catalog,
                                context={"token": "offline-fixture"}, frame=frame, fleet_ids=(0,), sdk={})
    assert result["status"] == "unavailable"
    assert result["reason"] == "native_read_grant_mismatch"


def test_partial_batch_keeps_budget_evidence_but_exposes_no_partial_fleets():
    _, frame, _ = inputs()
    catalog = SimpleNamespace(build_id=frame["build_id"], sdk_fingerprint=frame["sdk_fingerprint"],
                              instance_id=frame["instance_id"], native_object_query_types=("CFleet",),
                              native_object_query_max_bytes=8192, native_object_frozen_time_budget_us=50000)
    batch = SimpleNamespace(completed_count=1, stop_reason="time_budget", elapsed_ns=51000000, time_budget_us=50000)
    client = SimpleNamespace(bind_native_read=lambda **kw: None, inspect_native_objects=lambda **kw: batch)
    result = read_native_fleets(client, catalog=catalog, context={"token": "offline-fixture"},
                                frame=frame, fleet_ids=(0, 1), sdk={})
    assert result["status"] == "unavailable" and result["fleets"] == []
    assert result["evidence"]["batch_progress"] == {
        "stop_reason": "time_budget", "requested": 2, "completed": 1,
        "elapsed_ns": 51000000, "time_budget_us": 50000,
    }
