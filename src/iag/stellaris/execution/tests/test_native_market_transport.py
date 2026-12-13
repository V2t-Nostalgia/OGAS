"""Optional market conditions on the existing approve/Post journal and wire."""
from dataclasses import replace
import hashlib
import json
from types import SimpleNamespace

import pytest

from iag.stellaris.execution.native_market_conditions import (
    CLOCK, MarketConditionError, MarketConditionOutcomeUnknown, NativeMarketConditions,
)
from iag.stellaris.execution.native_runtime import (
    NativeProbeBinding, NativeRecoveredCommandCatalog, NativeRuntimeClient,
)
from iag.stellaris.execution.native_session import constraint_request

COMMAND = "market_buy_resource_command"
CONDITIONS = NativeMarketConditions("intent-" + "a" * 64, "buy", "minerals",
                                    "trade", 2, 20000000, 1234567, 792000, 792000, 2000)


def evidence(*, post):
    return {
        "schema": "ogas.native_market_condition_check.v1",
        "stage": "compared" if post else "permit_bound",
        "intent_id": CONDITIONS.intent_id, "clock": CLOCK,
        "deadline_qpc_ticks": 2000, "compared_at_qpc_ticks": 1900,
        "native_game_day": 792000, "bound_fixed": 1234567,
        "actual_fixed": 1234567 if post else None,
        "passed": True if post else None, "reason": "",
    }


class Client:
    _constraint_target_fields = staticmethod(NativeRuntimeClient._constraint_target_fields)

    def __init__(self):
        self.calls = []
        self.reply_evidence = "matching"
        self.reject = False
        self.confirmed_block = False
        self.payload_missing = False

    def _request(self, **kwargs):
        self.calls.append(kwargs)
        post = kwargs["action"] == "post_recovered_candidate"
        payload = {
            "status": "submission_blocked" if self.reject else "post_invoked" if post else "candidate_approved",
            "post_invoked": post and not self.reject,
        }
        if self.confirmed_block:
            payload.update(status="submission_blocked", post_invoked=False,
                           reason="market_intent_price_out_of_bounds")
        if self.payload_missing:
            payload = {}
        if self.reply_evidence == "matching":
            payload["native_market_condition_check"] = evidence(post=post)
        elif isinstance(self.reply_evidence, dict):
            payload["native_market_condition_check"] = self.reply_evidence
        raw = {
            "request_id": kwargs["request_id"], "outcome": (
                "rejected" if self.reject else "confirmed" if self.confirmed_block else "pending" if post else "confirmed"),
            "detail": "market_intent_price_out_of_bounds" if self.reject else "ok",
        }
        return SimpleNamespace(target_echo=json.dumps(payload), model_dump=lambda **_: raw)


@pytest.fixture
def fixture(tmp_path):
    client = Client()
    catalog = NativeRecoveredCommandCatalog(
        schema_version="iag.recovered_command_catalog.v1", build_id="sha256:" + "1" * 64,
        process_id=10, instance_id=30, probe_revision=47, sdk_fingerprint="f" * 64,
        commands=(COMMAND,), native_atomic_market_conditions_version=1,
        native_atomic_market_conditions_clock=CLOCK,
    )
    context = {
        "platform": "windows-x64", "world_identity": 20, "instance_id": 30,
        "game_date": 101, "country_id": 0, "token": "b" * 64, "sdk_fingerprint": "f" * 64,
    }
    proof = tmp_path / "proof.json"
    proof.write_text(json.dumps({
        "kind": "source_effect_review", "command_name": COMMAND,
        "build_id": catalog.build_id, "sdk_fingerprint": catalog.sdk_fingerprint,
        "actor_field": "country", "native_evidence": {"native_is_valid": True},
        "parameter_sources": {"resource": "minerals"}, "postcondition_query": "market_delta",
        "postcondition_contract": "state_delta",
    }), encoding="utf-8")
    arguments = dict(
        catalog=catalog, command_name=COMMAND, candidate_identity="c" * 64,
        bindings=(NativeProbeBinding(field="country", storage_kind="ref",
                                     reference_type="CCountry", value=0),),
        actor_field="country", proof=proof,
    )
    return client, context, tmp_path, arguments


def send(fixture, **kwargs):
    client, context, output, arguments = fixture
    return constraint_request(client, context, output, **{**arguments, **kwargs})


def test_legacy_wire_is_byte_identical_without_optional_conditions(fixture):
    client, context, _, arguments = fixture
    send(fixture, request_id="legacy")
    expected = (
        COMMAND, "auto", "0", "constraint_plan", "20", "101", "c" * 64, "f" * 64,
        "country~ref~0", "30", context["token"], "country", "state_delta",
        hashlib.sha256(arguments["proof"].read_bytes()).hexdigest(),
    )
    assert client.calls[0]["target_fields"] == expected
    assert "\t".join(client.calls[0]["target_fields"]).encode() == "\t".join(expected).encode()
    assert "market_conditions" not in json.loads(
        (fixture[2] / "requests/legacy/started.json").read_text(encoding="utf-8"))["selector"]


def test_approval_and_post_bind_same_wire_and_derive_original_request_id(fixture):
    client, _, output, _ = fixture
    send(fixture, request_id="approve", market_conditions=CONDITIONS)
    result = send(fixture, post=True, market_conditions=CONDITIONS)
    assert client.calls[0]["target_fields"] == client.calls[1]["target_fields"]
    assert len(client.calls[1]["target_fields"]) == 15  # 19 protocol fields including common prefix.
    assert client.calls[1]["target_fields"][-1] == CONDITIONS.to_wire()
    assert client.calls[1]["request_id"] == CONDITIONS.request_id
    assert result["payload"]["native_market_condition_check"]["passed"] is True
    assert json.loads((output / "requests" / CONDITIONS.request_id / "market-conditions.json")
                      .read_text(encoding="utf-8")) == {"wire": CONDITIONS.to_wire(), "clock": CLOCK}
    with pytest.raises(FileExistsError):
        send(fixture, post=True, market_conditions=CONDITIONS)
    assert len(client.calls) == 2


@pytest.mark.parametrize("update", [
    {"native_atomic_market_conditions_version": 0},
    {"native_atomic_market_conditions_version": 2},
    {"native_atomic_market_conditions_clock": None},
])
def test_missing_or_unknown_capability_refuses_before_any_transport(fixture, update):
    client, _, _, arguments = fixture
    arguments["catalog"] = arguments["catalog"].model_copy(update=update)
    with pytest.raises(MarketConditionError, match="native_market_conditions_unavailable"):
        send(fixture, market_conditions=CONDITIONS)
    assert client.calls == []
    assert not (fixture[2] / "requests").exists()


def test_old_catalog_defaults_to_unavailable():
    catalog = NativeRecoveredCommandCatalog(
        schema_version="iag.recovered_command_catalog.v1", build_id="old", process_id=1,
        instance_id=1, commands=(),
    )
    assert catalog.native_atomic_market_conditions_version == 0
    assert catalog.native_atomic_market_conditions_clock is None


@pytest.mark.parametrize("change", ["id", "direction", "platform"])
def test_wrong_identity_or_semantics_refuses_before_transport(fixture, change):
    kwargs = {"post": True, "market_conditions": CONDITIONS}
    if change == "id":
        kwargs["request_id"] = "different"
    elif change == "direction":
        kwargs["market_conditions"] = replace(CONDITIONS, direction="sell")
    else:
        fixture[1]["platform"] = "linux-x86_64"
    with pytest.raises(MarketConditionError):
        send(fixture, **kwargs)
    assert fixture[0].calls == []


@pytest.mark.parametrize("changes", [
    None, {"stage": "permit_bound"}, {"intent_id": "intent-" + "d" * 64},
    {"clock": "receipt_relative"}, {"deadline_qpc_ticks": 2001}, {"bound_fixed": 1234568},
    {"passed": False}, {"passed": 1}, {"actual_fixed": 1234568}, {"actual_fixed": True},
    {"native_game_day": 792001}, {"compared_at_qpc_ticks": 2000},
])
def test_post_without_matching_final_comparison_is_unknown_never_reposted(fixture, changes):
    client, _, output, _ = fixture
    client.reply_evidence = None if changes is None else {**evidence(post=True), **changes}
    with pytest.raises(MarketConditionOutcomeUnknown):
        send(fixture, post=True, market_conditions=CONDITIONS)
    directory = output / "requests" / CONDITIONS.request_id
    assert (directory / "completed.json").is_file()
    assert json.loads((directory / "condition-outcome-unknown.json")
                      .read_text(encoding="utf-8"))["replay_permitted"] is False
    with pytest.raises(FileExistsError):
        send(fixture, post=True, market_conditions=CONDITIONS)
    assert len(client.calls) == 1


def test_approval_without_condition_binding_stops_before_post(fixture):
    fixture[0].reply_evidence = None
    with pytest.raises(MarketConditionError, match="native_market_condition_evidence_mismatch"):
        send(fixture, market_conditions=CONDITIONS, request_id="approve")
    assert len(fixture[0].calls) == 1
    assert fixture[0].calls[0]["action"] == "approve_recovered_candidate"


def test_explicit_native_rejection_is_retained_without_claiming_post(fixture):
    fixture[0].reject = True
    fixture[0].reply_evidence = None
    result = send(fixture, post=True, market_conditions=CONDITIONS)
    assert result["response"]["outcome"] == "rejected"
    assert result["payload"]["post_invoked"] is False
    assert not (fixture[2] / "requests" / CONDITIONS.request_id / "condition-outcome-unknown.json").exists()


def test_actual_confirmed_submission_blocked_is_a_known_zero_post(fixture):
    client, _, output, _ = fixture
    client.confirmed_block = True
    client.reply_evidence = {
        **evidence(post=True), "passed": False, "actual_fixed": CONDITIONS.bound_fixed + 1,
        "reason": "market_intent_price_out_of_bounds",
    }
    result = send(fixture, post=True, market_conditions=CONDITIONS)
    assert result["response"]["outcome"] == "confirmed"
    assert result["payload"]["post_invoked"] is False
    assert result["payload"]["reason"] == "market_intent_price_out_of_bounds"
    assert not (output / "requests" / CONDITIONS.request_id / "condition-outcome-unknown.json").exists()
    assert len(client.calls) == 1


def test_confirmed_failure_evidence_for_a_different_intent_is_unknown(fixture):
    fixture[0].confirmed_block = True
    fixture[0].reply_evidence = {
        **evidence(post=True), "passed": False, "reason": "market_intent_price_out_of_bounds",
        "intent_id": "intent-" + "d" * 64,
    }
    with pytest.raises(MarketConditionOutcomeUnknown):
        send(fixture, post=True, market_conditions=CONDITIONS)
    assert len(fixture[0].calls) == 1


def test_pending_reply_without_post_attestation_is_unknown(fixture):
    fixture[0].payload_missing = True
    fixture[0].reply_evidence = None
    with pytest.raises(MarketConditionOutcomeUnknown):
        send(fixture, post=True, market_conditions=CONDITIONS)
    assert len(fixture[0].calls) == 1
