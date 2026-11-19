"""Driver preflight tests; these do not claim real-game/model acceptance."""
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import multi_empire_acceptance as acceptance


@pytest.mark.parametrize("failed", [False, True])
def test_run_lifecycle_does_not_depend_on_progress_stdout(tmp_path, monkeypatch, failed):
    config = tmp_path / "config.json"
    config.write_text("{}")
    driver = Mock(secret="", output=tmp_path)
    if failed:
        driver.observe_dates.side_effect = ValueError("original_failure")
    monkeypatch.setattr(acceptance, "Acceptance", Mock(return_value=driver))
    monkeypatch.setattr(acceptance.sys, "argv", ["acceptance", "run", str(config)])
    output = Mock(side_effect=BrokenPipeError("closed SSH output"))
    monkeypatch.setattr(acceptance, "print", output, raising=False)
    if failed:
        with pytest.raises(SystemExit) as error:
            acceptance.main()
        assert error.value.code == 1
        assert driver.record.call_args.args[0] == "failure.json"
        assert driver.record.call_args.args[1]["message"] == "original_failure"
    else:
        acceptance.main()
        driver.record.assert_called_once_with("run-result.json", {"status": "finished", "output": str(tmp_path)})
    driver.close.assert_called_once_with()
    output.assert_not_called()


def test_profiles_have_independent_endpoints_and_no_extra_decision_roles():
    first, second = acceptance.profile_for(0), acceptance.profile_for(1)
    assert first["experts"] == second["experts"] == []
    assert set(first["roles"]) == {"supreme_leader", "economy", "military", "diplomacy"}
    for role in first["roles"]:
        a, b = first["roles"][role], second["roles"][role]
        assert a["model"]["endpoint_id"] != b["model"]["endpoint_id"]
        assert a["model"]["model"] == b["model"]["model"] == "deepseek-flash"
        assert "api_key" not in a["model"]
        assert a["system_prompt"] == b["system_prompt"]
    first["roles"]["economy"]["model"]["model"] = "changed"
    assert second["roles"]["economy"]["model"]["model"] == "deepseek-flash"


@pytest.fixture
def frozen(tmp_path, monkeypatch):
    monkeypatch.setattr(acceptance.sys, "platform", "linux")
    config = {"countries": [0, 1], "control_port": 19600, "http_port": 19601}
    for name in acceptance.FROZEN_FILES:
        path = tmp_path / name
        path.write_text(name)
        config[name] = str(path)
        config[name + "_sha256"] = acceptance.headless.sha256(path)
    return config


def test_frozen_inputs_accept_exact_inputs(frozen):
    acceptance.validate_frozen(frozen)


@pytest.mark.parametrize("name", acceptance.FROZEN_FILES)
def test_changed_artifact_refused_before_launch(frozen, name):
    frozen[name + "_sha256"] = "0" * 64
    with pytest.raises(ValueError, match="Frozen input changed"):
        acceptance.validate_frozen(frozen)


@pytest.mark.parametrize("patch", [
    {"countries": [0, 0]}, {"countries": [0, 0, 1]}, {"control_port": 19470}, {"http_port": 19500},
    {"http_port": 19600},
])
def test_wrong_actor_or_port_boundary_refused(frozen, patch):
    config = deepcopy(frozen)
    config.update(patch)
    with pytest.raises(ValueError):
        acceptance.validate_frozen(config)


def test_windows_refused(frozen, monkeypatch):
    monkeypatch.setattr(acceptance.sys, "platform", "win32")
    with pytest.raises(RuntimeError, match="Linux-only"):
        acceptance.validate_frozen(frozen)


def test_one_empire_receipts_do_not_pass_two_empire_acceptance():
    result = acceptance.execution_coverage([0, 1], {
        "0": {"submitted": [{"accepted": True, "verified": True}]},
        "1": {"submitted": [{"accepted": True, "verified": False}]},
    })
    assert result["full_multi_empire_execution_verified"] is False
    assert result["incomplete_reasons"] == ["no_verified_execution_for_country_1"]


def test_each_empire_requires_its_own_verified_receipt():
    result = acceptance.execution_coverage([0, 1], {
        str(c): {"submitted": [{"accepted": True, "verified": True}]} for c in (0, 1)
    })
    assert result["full_multi_empire_execution_verified"] is True
    assert result["incomplete_reasons"] == []


@pytest.mark.parametrize("projected", [[33], [1]])
def test_owned_planet_projection_checks_identity_not_count(projected):
    visible = {"domains": {"economy": {"planets": [{"planet_id": 33}]},
        "military": {"systems": [{"owned_colony_ids": projected}]}}}
    if projected == [33]:
        assert acceptance.verify_owned_planet_projection(visible) == [33]
    else:
        with pytest.raises(ValueError, match="Planet identities disagree"):
            acceptance.verify_owned_planet_projection(visible)


@pytest.mark.parametrize("field,value", [
    ("observation_days", -1), ("observation_days", 361), ("observation_days", True),
    ("step_days", 0), ("step_days", 31), ("step_days", 1.5),
])
def test_date_observation_bounds_are_frozen(frozen, field, value):
    frozen[field] = value
    with pytest.raises(ValueError, match="Observation"):
        acceptance.validate_frozen(frozen)


@pytest.mark.parametrize("unknown", ["native", "harness", "suspended"])
def test_unknown_outcomes_never_advance_dates(unknown):
    driver = object.__new__(acceptance.Acceptance)
    driver.config = {"campaign_id": "two", "countries": [0, 1], "observation_days": 7}
    store = SimpleNamespace(intents=Mock(return_value=[]),
        uncertain_submissions=Mock(return_value=["unknown"] if unknown == "harness" else []))
    driver.platform = SimpleNamespace(harness=lambda _: SimpleNamespace(store=store))
    driver.validator = SimpleNamespace(store=SimpleNamespace(
        pending=Mock(return_value=["unknown"] if unknown == "native" else [])), engine=Mock())
    driver.provider = SimpleNamespace(native_suspended=unknown == "suspended")
    driver.calls = {}
    driver.record = Mock()
    with pytest.raises(RuntimeError, match="Unresolved native outcome"):
        driver.observe_dates({"0": {}, "1": {}})
    driver.validator.engine.advance.assert_not_called()


@pytest.mark.parametrize("invalid", [None, {"world_identity": 8}, {"instance_id": 9},
    {"country_id": 1}, {"post_invoked": True}, {"fixture_paused": False},
    {"game_date_before": None}, {"game_date_before": 1192, "game_date_after": 1192},
    {"game_date_after": 1264}])
def test_cross_date_context_requires_a_fresh_read_only_same_world_probe(invalid):
    driver = object.__new__(acceptance.Acceptance)
    context = {"world_identity": 5, "instance_id": 6, "country_id": 0, "game_date": 1216}
    sample = dict(world_identity=5, instance_id=6, country_id=0, game_date_before=1240,
        game_date_after=1240, fixture_paused=True, post_invoked=False)
    sample.update(invalid or {})
    driver.validator = SimpleNamespace(context=dict(context), probe=Mock(return_value=SimpleNamespace(**sample)))
    driver.provider = SimpleNamespace(context=dict(context))
    if invalid:
        with pytest.raises(RuntimeError, match="original frozen Native identity"):
            driver.refresh_native_date()
        assert driver.validator.context == driver.provider.context == context
    else:
        assert driver.refresh_native_date()["game_date"] == 1240
        assert driver.validator.context == driver.provider.context == dict(context, game_date=1240)
    driver.validator.probe.assert_called_once_with(acceptance.START)
