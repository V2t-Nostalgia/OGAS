"""Synthetic Stage-0 runtime observation at the actual military chat boundary."""

import copy
import json
from types import SimpleNamespace as S

import pytest

from iag.military.tests.support import plan_tree
from iag.platform.service import PlatformService
from iag.platform.session_policy import SessionWriteDenied
from iag.platform.tests.test_desktop_execution import MOVE, grant, launch, signed_in
from iag.platform.tests.test_desktop_execution import (
    desktop_backend as desktop_backend,  # noqa: PLC0414 - pytest fixture export
)
from iag.platform.tests.test_launch import (
    install as install,  # noqa: PLC0414 - pytest fixture export
)
from iag.platform.tests.test_read_only_planning import wait_job


@pytest.fixture
def scoped(tmp_path, monkeypatch):
    raw = plan_tree()
    service = PlatformService(tmp_path / "data", read_only_planning=True)
    service._operator_read_only = False
    service._desktop_native = True
    service.store.put("settings", "global", {"session_id": raw["session_id"]})
    bound = {
        "country_id": 0,
        "world_identity": 10,
        "instance_id": 20,
        "pid": 11,
        "start_ticks": "12",
        "build_id": "synthetic-exact-build",
        "sdk_fingerprint": "a" * 64,
        "token": "fixture-private",
    }
    native = {
        "authorized": True,
        "single_player": True,
        "paused": True,
        "authorized_country_ids": [0],
        "country_id": 0,
        "world_identity": 10,
        "instance_id": 20,
        "game_date": 45,
    }
    state = S(
        raw=raw,
        native=native,
        date="2204.02.01",
        reads=[],
        catalog_requests=[],
        active=True,
        origin=1,
        reader_reason=None,
        after_read=lambda: None,
    )
    service.require_scope = lambda *args: None
    service.require_live_game = lambda: None
    service._require_current_autonomy = lambda: None
    service._windows_native_session = bound
    service._session_launch = {"pipe": "synthetic-only"}
    service._platform_native_status = lambda: dict(native)
    service._live_campaign_identity = lambda **kw: {
        "player_country_id": 0,
        "date": state.date,
    }
    automatic_turn = service.automatic_turn
    service.automatic_turn = S(
        external_permit=S(open=lambda: state.active), context=lambda _: None
    )
    service.visible = lambda _: copy.deepcopy(raw)
    def describe_recovered_commands(*, request_id):
        state.catalog_requests.append(request_id)
        return S()

    client = S(describe_recovered_commands=describe_recovered_commands)
    play = S(client=client, provider=S(sdk={"build_id": bound["build_id"]}))
    service.native_ports.adapters = {"fleet_operations": S(service=lambda *args: play)}
    client.capture_observation_save = lambda **kw: pytest.fail(
        "Manual military must never capture a save"
    )

    def read(client_, **kw):
        assert client_ is client and kw["context"] is not None
        state.reads.append(kw["fleet_ids"])
        state.after_read()
        if state.reader_reason:
            return {"status": "unavailable", "reason": state.reader_reason}
        return {
            "status": "native_observation",
            "frame": dict(kw["frame"]),
            "fleets": [
                {
                    "fleet_id": fleet,
                    "owner_country_id": kw["frame"]["country_id"],
                    "movement": {
                        "current_system_id": state.origin,
                        "target_system_id": None,
                        "state": "idle",
                    },
                }
                for fleet in kw["fleet_ids"]
            ],
        }

    monkeypatch.setattr(
        "iag.platform.runtime_military_observation.read_native_fleets", read
    )
    state.service = service
    yield state
    service.native_ports.adapters = {}
    service._desktop_native = False
    service._operator_read_only = True
    service.automatic_turn = automatic_turn
    service.close()


def test_stale_save_is_historical_and_runtime_frame_is_persisted_without_capture(
    scoped,
):
    world = scoped.service._synchronize_military_observation(0)
    assert len(scoped.catalog_requests) == 1
    assert scoped.catalog_requests[0].startswith("military-catalog-")
    assert world["game_date"] == scoped.date != scoped.raw["game_date"]
    assert world["snapshot_id"] == scoped.raw["snapshot_id"]
    domain = world["domains"]["military"]
    assert domain["runtime_observation"]["status"] == "native_observation"
    assert (
        domain["runtime_observation"]["saved_source"]["game_date"]
        == scoped.raw["game_date"]
    )
    facts = domain["fact_sources"]["11"]
    assert facts["movement"]["source"] == "native_runtime"
    assert facts["military_power"]["source"] == "save"
    events = scoped.service.store.events_after(scoped.service.session_id, (0,))
    assert events[-1]["kind"] == "runtime_military_observation"
    assert events[-1]["payload"]["observation"] == world
    assert "fixture-private" not in json.dumps(events)


def test_current_date_is_read_again_without_save_and_same_date_changes_are_observed(
    scoped,
):
    scoped.date = scoped.raw["game_date"]
    scoped.service._synchronize_military_observation(0)
    scoped.origin = 4
    world = scoped.service._synchronize_military_observation(0)
    assert len(scoped.reads) == 2
    assert (
        world["domains"]["military"]["fleets"][0]["movement"]["current_system_id"] == 4
    )


@pytest.mark.parametrize(
    "field,value",
    [
        ("country_id", 1),
        ("world_identity", 99),
        ("instance_id", 99),
        ("authorized_country_ids", []),
        ("paused", None),
        ("authorized", None),
        ("single_player", None),
    ],
)
def test_unknown_or_mismatched_runtime_window_refuses_before_read(scoped, field, value):
    scoped.native[field] = value
    with pytest.raises(
        SessionWriteDenied, match="military_runtime_actor_or_window_mismatch"
    ):
        scoped.service._synchronize_military_observation(0)
    assert scoped.reads == []


def test_wrong_saved_actor_is_refused(scoped):
    scoped.raw["country_id"] = 1
    with pytest.raises(
        SessionWriteDenied, match="military_runtime_actor_or_snapshot_mismatch"
    ):
        scoped.service._synchronize_military_observation(0)
    assert not scoped.reads


@pytest.mark.parametrize(
    "change,reason",
    [("cancel", "automatic_turn_finished"), ("date", "military_runtime_frame_changed")],
)
def test_cancel_or_frame_change_during_read_does_not_admit_world(
    scoped, change, reason
):
    def changed():
        if change == "cancel":
            scoped.active = False
        else:
            scoped.native["game_date"] += 1

    scoped.after_read = changed
    with pytest.raises(SessionWriteDenied, match=reason):
        scoped.service._synchronize_military_observation(0)
    assert len(scoped.reads) == 1


def test_unsupported_reader_remains_an_explicit_dated_fallback(scoped):
    scoped.reader_reason = "runtime_military_reader_missing_CFleet_serialization_export"
    world = scoped.service._synchronize_military_observation(0)
    metadata = world["domains"]["military"]["runtime_observation"]
    assert (
        metadata["status"] == "unavailable"
        and metadata["reason"] == scoped.reader_reason
    )
    assert (
        world["domains"]["military"]["fleets"]
        == scoped.raw["domains"]["military"]["fleets"]
    )
    assert metadata["saved_source"]["game_date"] == scoped.raw["game_date"]


@pytest.mark.parametrize("accepted", [False, True])
def test_platform_dated_source_exact_target_uses_current_native_predicate(
    scoped, monkeypatch, accepted
):
    from iag.stellaris.execution.native_runtime import NativeRuntimeOutcome
    from iag.stellaris.execution.tests.test_windows_fleet import query, rig

    state = rig(
        monkeypatch,
        fleet_id=11,
        outcome=(
            NativeRuntimeOutcome.CONFIRMED
            if accepted
            else NativeRuntimeOutcome.REJECTED
        ),
    )
    service = scoped.service
    scoped.reader_reason = "runtime_military_reader_missing_CFleet_serialization_export"
    service._campaign_binding = {"state": "bound"}
    service.observations.snapshot = S(
        identity=S(sha256=scoped.raw["snapshot_id"]),
        index=S(numeric_map=lambda _: {}),
        fleet_profile=lambda **kw: scoped.raw["domains"]["military"],
    )
    source = service._windows_fleet_observation(0)
    current = source["runtime_observation"]["frame"]
    state.service.windows_fleet_source = lambda country: source
    state.service.provider.context = current
    state.service.provider.client.inspect_campaign_identity = lambda: {
        "player_country_id": 0,
        "date": scoped.date,
    }
    state.frame.update(
        world_identity=current["world_identity"],
        instance_id=current["instance_id"],
        game_date=current["native_game_date"],
    )
    result = query(state, {"fleet_id": 11, "destination_system_id": 4})
    assert state.calls == [({"fleet_id": 11, "destination_system_id": 4}, True, None)]
    assert source["fact_sources"]["11"]["movement"]["source"] == "save"
    assert (
        result["fleet_observation"]["saved_source"]["game_date"]
        == scoped.raw["game_date"]
    )
    assert result["status"] == ("native_valid" if accepted else "rule_not_satisfied")


def test_managed_read_uses_acknowledged_actor_context_and_claim(scoped, monkeypatch):
    service = scoped.service
    scoped.raw["country_id"] = 1
    scoped.native["authorized_country_ids"] = [0, 1]
    host = service._windows_native_session
    actor = {
        **host,
        "country_id": 1,
        "controller_country_id": 0,
        "execution_scope": {
            "kind": "managed_empire",
            "world_generation": 7,
            "claim_sequence": 3,
        },
    }
    service.automatic_turn.context = lambda country: (
        "synthetic-only",
        {**host, "decision_actor_identity": [1, 7, 3]},
    )
    calls = []

    def bind(country, *, read_only):
        assert country == 1 and read_only is True
        return actor, None

    service._managed_controller = lambda: S(bind=bind)
    service.executor.native_client = lambda: S()

    def current(client, context):
        calls.append(context)
        return {**scoped.native, "country_id": 1}

    monkeypatch.setattr(
        "iag.stellaris.execution.native_windows.current_session_status", current
    )
    world = service._synchronize_military_observation(1)
    assert world["runtime_frame"]["country_id"] == 1
    assert world["runtime_frame"]["player_country_id"] == 0
    assert calls and all(context["country_id"] == 1 for context in calls)
    actor["execution_scope"]["claim_sequence"] = 4
    with pytest.raises(SessionWriteDenied, match="military_runtime_actor_mismatch"):
        service._synchronize_military_observation(1)


@pytest.mark.parametrize("role", ["economy", "military", "diplomacy"])
def test_each_actual_department_chat_gets_current_header_and_dated_save_facts(
    desktop_backend, monkeypatch, role
):
    f = desktop_backend
    launch(f)
    scope = signed_in(f)
    f.call(
        "empires/0/config",
        {
            "roles": {
                name: {
                    "model": {
                        "model": "fixture-" + name,
                        "base_url": "http://127.0.0.1:1",
                    }
                }
                for name in ("economy", "military", "diplomacy")
            }
        },
    )
    f.call("tick", {"run_models": False})
    grant(f, scope, "move_fleet")
    f.runtime.paused = True
    f.call("tick", {"run_models": False})
    saved_date = f.service.observations.game_date
    f.runtime.date = "2231.04.13"
    f.runtime.capture_observation_save = lambda **kw: pytest.fail(
        "No department-chat save capture"
    )
    seen = []
    harness = f.service.harness(0)
    tick = harness.tick

    def record(*args, **kw):
        seen.append(args[2])
        return tick(*args, **kw)

    monkeypatch.setattr(harness, "tick", record)
    original = f.service.completion_fn

    def complete(endpoint, messages, **kw):
        if any(
            "Form a concise department brief" in str(row.get("content"))
            for row in messages
        ):
            return original(endpoint, messages, **kw)
        return {
            "tool_calls": [
                {
                    "id": "query",
                    "function": {
                        "name": "finalize_plan",
                        "arguments": json.dumps(
                            {
                                "reply_kind": "query",
                                "tasks": [],
                                **(
                                    {"evidence_basis": []}
                                    if role == "diplomacy"
                                    else {}
                                ),
                                "answer_sentences": [
                                    {
                                        "text": "收到查询。",
                                        "kind": "acknowledgment",
                                        "evidence_refs": [],
                                    }
                                ],
                            }
                        ),
                    },
                }
            ]
        }

    f.service.completion_fn = complete
    result = wait_job(
        f.call, f.call("empires/0/chat", {"role": role, "message": "现在的观测日期？"})
    )
    assert not result["errors"] and seen
    world = seen[0]
    assert world["game_date"] == f.runtime.date != saved_date
    assert world["fact_sources"]["game_date"]["source"] == "native_runtime"
    assert world["saved_source"]["game_date"] == saved_date
    for domain in ("economy", "diplomacy"):
        facts = world["domains"][domain]["fact_sources"]
        assert facts and all(
            fact["source"] == "save" and fact["game_date"] == saved_date
            for fact in facts.values()
        )
    assert result["role_responses"][0].get("plan_id") is None
    assert f.call("empires/0/plans")["plans"] == []
    assert not f.runtime.posts


def test_stale_actual_chat_receives_runtime_world_and_exact_quote_without_save(
    desktop_backend, monkeypatch
):
    f = desktop_backend
    launch(f)
    scope = signed_in(f)
    f.call("tick", {"run_models": False})
    grant(f, scope, "move_fleet")
    f.runtime.paused = True
    f.call("tick", {"run_models": False})
    saved_date = f.service.observations.game_date
    f.runtime.date = "2231.04.13"
    f.runtime.capture_observation_save = lambda **kw: pytest.fail(
        "No manual save capture"
    )
    # Inject only the qualified object reader boundary. HTTP/model/NativePorts,
    # current-frame merge, current fleet source and receipt persistence are real.
    f.service.native_ports.adapters["fleet_operations"].service(
        f.service.session_id, 0
    ).provider.sdk = {}

    def read(client, **kw):
        return {
            "status": "native_observation",
            "frame": dict(kw["frame"]),
            "fleets": [
                {
                    "fleet_id": fleet,
                    "owner_country_id": 0,
                    "movement": {
                        "current_system_id": 7,
                        "target_system_id": None,
                        "state": "idle",
                    },
                }
                for fleet in kw["fleet_ids"]
            ],
        }

    monkeypatch.setattr(
        "iag.platform.runtime_military_observation.read_native_fleets", read
    )
    seen = []
    harness = f.service.harness(0)
    tick = harness.tick

    def record(*args, **kw):
        seen.append(args[2])
        return tick(*args, **kw)

    monkeypatch.setattr(harness, "tick", record)
    result = wait_job(
        f.call,
        f.call(
            "empires/0/chat", {"role": "military", "message": "现有舰队前进到盖尔多"}
        ),
    )
    assert not result["errors"] and seen[0]["game_date"] == f.runtime.date != saved_date
    assert (
        seen[0]["domains"]["military"]["runtime_observation"]["status"]
        == "native_observation"
    )
    quote_source = f.service._windows_fleet_observation(0)
    assert quote_source["runtime_observation"]["frame"]["game_date"] == f.runtime.date
    assert quote_source["save_sha256"] == seen[0]["snapshot_id"]
    assert result["query_results"][0]["instances"][0]["parameters"] == MOVE
    assert f.runtime.posts == ["move_fleet"]
    assert f.call("empires/0/plans")["plans"][0]["plan_id"]
    assert (
        f.call("bridge/executions")["executions"][0]["raw_state"]
        == "provisional_pending_save"
    )
    assert f.service.observations.game_date == saved_date
