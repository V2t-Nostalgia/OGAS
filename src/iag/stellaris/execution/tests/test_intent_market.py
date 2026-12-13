"""Real query_native_actions/NativePlay composition over an injected Native client.

All prices, identities, resource witnesses and saves here are synthetic fixtures,
not evidence of any live 4.6.2 runtime or actual gameplay qualification.
"""

from copy import deepcopy
from types import SimpleNamespace as S
from unittest.mock import Mock

import pytest

from iag.stellaris.execution import intent_market as market
from iag.stellaris.execution import windows_department as department
from iag.stellaris.execution.action_registry import ActionRisk
from iag.stellaris.execution.broker import ExecutionAuthority
from iag.stellaris.execution.intent_contract import (
    IntentError,
    compare_quote,
    freeze_intent,
)
from iag.stellaris.execution.native_capabilities import NativeCapabilityStore
from iag.stellaris.execution.native_play import NativePlayProvider, NativePlayService
from iag.stellaris.execution.native_runtime import NativeMarketQuote
from iag.stellaris.execution.native_windows import windows_sdk
from iag.stellaris.execution.product_actions import PRODUCT_ACTIONS
from iag.stellaris.execution.tests.test_native_capabilities import (
    context,
    manifest,
    validation,
)

# Readonly synthetic SDK metadata only: each receiving branch supplies its own
# last declared market build. This is not evidence for that executable/profile.
DECLARED_WINDOWS_BUILD = PRODUCT_ACTIONS["market_buy_resource"].builds[-1]


def case(
    tmp_path,
    *,
    direction="buy",
    quote_changes=None,
    with_targets=True,
    balances=None,
    upkeep=None,
):
    action = "market_" + direction + "_resource"
    ctx = context().model_copy(update={"build_id": DECLARED_WINDOWS_BUILD})
    store = NativeCapabilityStore(tmp_path / "capabilities.sqlite", ctx)
    state = S(
        frame={
            "world_identity": 20,
            "instance_id": 30,
            "country_id": 0,
            "game_date": 42,
            "paused": True,
            "post_invocations": 0,
            "authorized": True,
            "single_player": True,
        },
        day="2260.01.01",
        denial=None,
        upkeep={} if upkeep is None else upkeep,
    )
    native = {
        "resource_key": "alloys",
        "direction": direction,
        "lots": 3,
        "quantity_fixed": 7500000,
        "currency_key": "trade",
        "total_fixed": 39780001,
        "ui_price": 398,
        "credit_fixed": None,
    }
    if direction == "sell":
        native.update(total_fixed=5332138, ui_price=53, credit_fixed=5300000)
    native.update(quote_changes or {})
    state.native_quote = NativeMarketQuote(**native)
    target = {"resource_key": "alloys", "lots": 3}
    saved = S(
        same_version=True,
        visible={"game_date": state.day, "snapshot_id": "b" * 64},
        snapshot=S(index=None),
        query=Mock(
            return_value={
                "candidates": [{"parameters": target, "evidence": {}}],
                "truncated": False,
            }
        ),
    )
    client = Mock()
    client.inspect_campaign_identity.side_effect = lambda: {
        "date": state.day,
        "raw_date": state.frame["game_date"],
        "player_country_id": 0,
    }
    catalog = S(
        commands=tuple(department.COMMANDS.values()),
        build_id=DECLARED_WINDOWS_BUILD,
        sdk_fingerprint=ctx.sdk_fingerprint,
        instance_id=30,
    )
    client.describe_recovered_commands.return_value = catalog
    session = {
        **ctx.model_dump(mode="json"),
        "platform": "windows-x64",
        "pid": ctx.process_id,
        "start_ticks": ctx.process_start_ticks,
    }
    world = S(context={"game_date": 42}, invalidate_observations=Mock())
    provider = NativePlayProvider(
        client,
        session,
        windows_sdk(DECLARED_WINDOWS_BUILD),
        store,
        tmp_path / "native",
        world=world,
    )
    compiled = manifest().model_copy(update={"build_id": DECLARED_WINDOWS_BUILD, "tools": ()})
    client.describe_tools.side_effect = lambda **_: provider.manifest(compiled)
    authority = ExecutionAuthority(
        application_id="economy_governance",
        execution_authorized=True,
        granted_action_types=(action,),
        actor_country_id=0,
        allowed_risk_classes=(
            ActionRisk.STATE_CHANGE,
            ActionRisk.IRREVERSIBLE_STATE_CHANGE,
        ),
    )
    service = NativePlayService(provider, authority, campaign_id="synthetic-campaign")
    operator = S(
        status=lambda: deepcopy(state.frame), pause=Mock(), resume=Mock(), close=Mock()
    )
    provider._operator = operator
    provider.operator_factory = Mock(
        side_effect=AssertionError("adapter acquired an operator")
    )
    service.department_snapshot_source = lambda _: saved
    service.execute_instance = Mock(side_effect=AssertionError("legacy submit called"))
    service.broker.execute = Mock(side_effect=AssertionError("Broker called"))

    def validate(**kw):
        cap = S(
            command_name=kw["command_name"],
            class_name="",
            context=ctx,
            candidate_id=kw["candidate_identity"],
            bindings=kw["bindings"],
        )
        return validation(cap).model_copy(
            update={
                "native_market_quote": state.native_quote,
                "native_monthly_upkeep": state.upkeep,
                "game_date_before": state.frame["game_date"],
                "game_date_after": state.frame["game_date"],
            }
        )

    client.validate_constraint_candidate.side_effect = validate
    proposal = {
        "logical_key": "synthetic-message",
        "action_type": action,
        "targets": [{"kind": "resource", "id": "alloys", "generation": 3}],
        "amount": {
            "lots": 3,
            "quantity_fixed": 7500000,
            "quantity_per_lot_fixed": 2500000,
            "scale": 100000,
            "unit": "alloys",
        },
        "bounds": {
            "max_debits": {"trade": 50000000}
            if direction == "buy"
            else {"alloys": 7500000},
            "min_credits": {} if direction == "buy" else {"trade": 5300000},
        },
        "valid_through_game_day": "2260.01.03",
    }
    origin = {
        "campaign_id": service.campaign_id,
        "timeline_id": 1,
        "actor_country_id": 0,
        "controller_country_id": 0,
        "scope_id": "local_player",
        "scope_generation": 3,
        "department": "economy",
        "application_id": "economy_governance",
        "decision_id": "D",
        "plan_id": None,
        "task_id": "T",
        "source_kind": "player_explicit",
        "source_id": "M",
        "decision_game_day": state.day,
        "build_id": DECLARED_WINDOWS_BUILD,
        "sdk_fingerprint": ctx.sdk_fingerprint,
    }
    intent = freeze_intent(
        proposal,
        context=origin,
        decision_frame={
            "frame_id": "decision-frame",
            "sha256": "a" * 64,
            "game_day": state.day,
            "quotes": [],
        },
    )
    window = {
        "window_id": "W",
        "permit_id": "P",
        "game_day": state.day,
        "deadline_monotonic": 2.0,
        "scope_binding": origin,
        "build_id": DECLARED_WINDOWS_BUILD,
        "sdk_fingerprint": ctx.sdk_fingerprint,
    }
    gate = Mock(side_effect=lambda *_: state.denial)
    close = Mock()
    witness = Mock(
        return_value={
            "targets": deepcopy(proposal["targets"]),
            "evidence": {"witness_id": "synthetic-current-resource-definition"},
        }
    )
    port = market.make_native_market_port(
        service,
        open_window=lambda _: window,
        check_window=gate,
        close_window=close,
        target_witness=witness if with_targets else None,
        read_balances=(lambda *_: balances) if balances is not None else None,
        monotonic=lambda: 0,
    )
    return S(
        port=port,
        intent=intent,
        value=intent.to_dict(),
        service=service,
        state=state,
        saved=saved,
        operator=operator,
        gate=gate,
        close=close,
        witness=witness,
        window=port.open(intent.to_dict()),
    )


def quoted(c, attempt_id="A"):
    result = c.port.quote(c.value, c.window, attempt_id=attempt_id, deadline=2)
    assert result["status"] == "quoted", result
    return result["quote"]


def assert_no_write_or_pause(c):
    c.service.execute_instance.assert_not_called()
    c.service.broker.execute.assert_not_called()
    c.operator.pause.assert_not_called()
    c.operator.resume.assert_not_called()
    c.service.provider.operator_factory.assert_not_called()
    c.service.client.recovered_command_request.assert_not_called()


def test_buy_uses_actual_market_price_full_order_and_preserves_mapping(
    tmp_path, monkeypatch
):
    interpreter = Mock(wraps=market._market_price)
    monkeypatch.setattr(market, "_market_price", interpreter)
    c = case(tmp_path)
    quote = quoted(c)
    interpreter.assert_called_once()
    assert quote["debits_fixed"] == {"trade": 39780001}
    assert quote["debits_fixed"]["trade"] != 398 * 100000
    assert quote["credits_fixed"] == {"alloys": 7500000}
    assert quote["amount"]["lots"] == 3
    assert quote["amount"]["quantity_per_lot_fixed"] == 2500000
    assert quote["money_scale"] == 100000
    assert quote["game_day"] == c.state.day
    assert quote["build_id"] == DECLARED_WINDOWS_BUILD
    assert quote["sdk_fingerprint"] == c.value["origin"]["sdk_fingerprint"]
    assert quote["evidence"]["actor_country_id"] == 0
    assert quote["evidence"]["native_frame"]["game_date"] == 42
    assert quote["evidence"]["market_quote"]["currency_key"] == "trade"
    mapping = c.port.server_mapping(quote["quote_id"])
    assert mapping["prepared_action"]["request_id"] == c.intent.request_id
    assert mapping["offer"]["instance_id"] == quote["evidence"]["offer_id"]
    assert (
        mapping["native_validation"]["native_market_quote"]["total_fixed"] == 39780001
    )
    assert (
        mapping["native_candidate"]["candidate_id"] == quote["evidence"]["candidate_id"]
    )
    assert compare_quote(c.intent, quote)["ok"] is True
    assert c.service.client.validate_constraint_candidate.call_count == 1
    assert c.port.check(c.value, c.window, quote) == {
        "status": "quoted",
        "quote": quote,
    }
    c.port.close(c.window)
    c.close.assert_called_once()
    assert_no_write_or_pause(c)


def test_sell_compares_floor_truncated_actual_credit_not_exact_total(tmp_path):
    c = case(tmp_path, direction="sell")
    quote = quoted(c)
    assert quote["debits_fixed"] == {"alloys": 7500000}
    assert quote["credits_fixed"] == {"trade": 5300000}
    assert quote["evidence"]["price_proceeds_exact_native_fixed"] == {"trade": 5332138}
    assert compare_quote(c.intent, quote)["ok"] is True
    c.value["bounds"]["min_credits"]["trade"] = 5300001
    # Re-freeze an independently authorized higher floor, retaining original provenance.
    proposal = {
        key: c.value[key] for key in ("action_type", "targets", "amount", "bounds")
    }
    proposal["logical_key"] = "higher-floor"
    intent = freeze_intent(
        proposal,
        context=c.value["origin"],
        decision_frame={
            "frame_id": "F",
            "sha256": "a" * 64,
            "game_day": c.state.day,
            "quotes": [],
        },
    )
    comparison = compare_quote(intent, quote)
    assert comparison["status"] == "price_out_of_bounds"
    assert_no_write_or_pause(c)


@pytest.mark.parametrize("missing", ["price", "seller_credit", "upkeep"])
def test_missing_current_money_remains_unknown(tmp_path, missing):
    c = case(tmp_path, direction="sell")
    if missing == "price":
        c.state.native_quote = None
    elif missing == "seller_credit":
        c.state.native_quote = c.state.native_quote.model_copy(
            update={"credit_fixed": None}
        )
    else:
        c.state.upkeep = None
    quote = quoted(c)
    assert quote["cost_status"] == "unknown"
    if missing in {"price", "seller_credit"}:
        assert quote["credits_fixed"] is None
    else:
        assert quote["monthly_upkeep_fixed"] is None
        assert quote["credits_fixed"] == {"trade": 5300000}
    assert compare_quote(c.intent, quote)["reason"] == "unknown_cost"
    assert_no_write_or_pause(c)


@pytest.mark.parametrize(
    "changes,status,reason",
    [
        ({"lots": 1}, "quote_unavailable", "market_quantity_or_scale_changed"),
        (
            {"quantity_fixed": 7500001},
            "quote_unavailable",
            "market_quantity_or_scale_changed",
        ),
        ({"currency_key": "energy"}, "quote_unavailable", "market_currency_changed"),
        ({"direction": "sell"}, "quote_unavailable", "market_direction_changed"),
        ({"resource_key": "minerals"}, "target_gone", "market_resource_changed"),
    ],
)
def test_native_market_semantics_cannot_change(tmp_path, changes, status, reason):
    c = case(tmp_path, quote_changes=changes)
    result = c.port.quote(c.value, c.window, attempt_id="A", deadline=2)
    assert result["status"] == status, result
    assert result["reason"] == reason
    assert c.service.client.validate_constraint_candidate.call_count == 1
    assert_no_write_or_pause(c)


def test_prepared_action_semantic_binding_is_checked(tmp_path):
    c = case(tmp_path)
    original = c.service._offer_action
    c.service._offer_action = lambda *args: original(*args).model_copy(
        update={"action_type": "market_sell_resource"}
    )
    result = c.port.quote(c.value, c.window, attempt_id="A", deadline=2)
    assert result["reason"] == "native_semantic_binding_changed"
    assert_no_write_or_pause(c)


def test_public_native_proof_and_price_injection_does_not_override_server_record(
    tmp_path,
):
    c = case(tmp_path)

    def inject(result):
        offer = result["instances"][0]
        offer["native_validation"] = {
            "native_is_valid": True,
            "native_market_quote": {"total_fixed": 1},
        }
        offer["parameter_sources"]["price_native_fixed"] = {"trade": 1}
        offer["parameter_sources"]["market_quote"]["total_fixed"] = 1
        return result

    c.service.evidence_enricher = inject
    quote = quoted(c)
    assert quote["debits_fixed"] == {"trade": 39780001}
    forged = deepcopy(quote)
    forged["debits_fixed"]["trade"] = 1
    forged["evidence"]["native_is_valid"] = True
    assert (
        c.port.check(c.value, c.window, forged)["reason"] == "quote_not_server_issued"
    )
    for data in ({}, {"qualified": True, "write_enabled": True, "quote": forged}):
        assert c.port.submit_if(data)["post_invoked"] is False
    assert_no_write_or_pause(c)


def test_current_authority_revocation_after_quote_blocks_check(tmp_path):
    c = case(tmp_path)
    quote = quoted(c)
    c.service.authority = c.service.authority.model_copy(
        update={"granted_action_types": ()}
    )
    result = c.port.check(c.value, c.window, quote)
    assert (result["status"], result["reason"]) == (
        "scope_denied",
        "action_authority_revoked",
    )
    assert c.service.client.validate_constraint_candidate.call_count == 1
    assert_no_write_or_pause(c)


def test_platform_gate_is_rechecked_and_precise_denial_is_terminal(tmp_path):
    c = case(tmp_path)
    quote = quoted(c)
    c.state.denial = {
        "status": "scope_denied",
        "reason": "permit_revoked",
        "post_invoked": False,
    }
    assert c.port.check(c.value, c.window, quote) == c.state.denial
    assert c.gate.call_count >= 4
    assert_no_write_or_pause(c)


@pytest.mark.parametrize(
    "change,status",
    [
        ("actor", "scope_denied"),
        ("build", "build_unqualified"),
        ("sdk", "build_unqualified"),
        ("multiplayer", "scope_denied"),
        ("pause", "window_unavailable"),
    ],
)
def test_live_gates_cannot_be_overridden_by_old_quote(tmp_path, change, status):
    c = case(tmp_path)
    quote = quoted(c)
    if change == "actor":
        c.service.authority = c.service.authority.model_copy(
            update={"actor_country_id": 1}
        )
    elif change in {"build", "sdk"}:
        field = "build_id" if change == "build" else "sdk_fingerprint"
        c.service.store.context = c.service.store.context.model_copy(
            update={field: "c" * 64}
        )
    elif change == "multiplayer":
        c.state.frame["single_player"] = False
    else:
        c.state.frame["paused"] = False
    result = c.port.check(c.value, c.window, quote)
    assert result["status"] == status
    assert result["post_invoked"] is False
    assert_no_write_or_pause(c)


def test_unknown_runtime_balance_is_explicit_and_save_stocks_are_not_read(tmp_path):
    c = case(tmp_path)
    c.saved.visible["stocks"] = {"trade": 999999999999}
    quote = quoted(c)
    assert quote["balances_fixed"] is None
    assert quote["evidence"]["runtime_budget_status"] == "unknown"
    assert (
        quote["evidence"]["runtime_budget_reason"]
        == "current_runtime_balances_unavailable"
    )
    assert_no_write_or_pause(c)


def test_qualified_runtime_balances_keep_integer_precision(tmp_path):
    c = case(tmp_path, balances={"trade": 50000001})
    quote = quoted(c)
    assert quote["balances_fixed"] == {"trade": 50000001}
    assert quote["evidence"]["runtime_budget_status"] == "current_engine"


def test_native_is_valid_does_not_prove_target_generation(tmp_path):
    c = case(tmp_path, with_targets=False)
    quote = quoted(c)
    assert quote["targets"][0]["generation"] is None
    assert quote["evidence"]["target_witness"]["status"] == "unknown"
    assert compare_quote(c.intent, quote)["ok"] is False
    assert_no_write_or_pause(c)


def test_target_generation_change_is_not_refreshable(tmp_path):
    c = case(tmp_path)
    c.witness.return_value["targets"][0]["generation"] = 4
    result = c.port.quote(c.value, c.window, attempt_id="A", deadline=2)
    assert (result["status"], result["reason"]) == (
        "target_gone",
        "market_target_generation_changed",
    )


def test_known_expired_pre_send_quote_can_be_refreshed_only_by_parent(tmp_path):
    c = case(tmp_path)
    first = quoted(c)
    c.state.frame["game_date"] = 43
    c.state.day = "2260.01.02"
    assert c.port.check(c.value, c.window, first) == {
        "status": "refreshable",
        "reason": "quote_expired",
        "post_invoked": False,
    }
    assert c.service.client.validate_constraint_candidate.call_count == 1
    c.saved.visible["game_date"] = c.state.day
    second = quoted(c, "B")
    assert second["game_day"] == "2260.01.02"
    assert second["quote_id"] != first["quote_id"]
    assert c.service.client.validate_constraint_candidate.call_count == 2
    assert (
        c.port.server_mapping(second["quote_id"])["prepared_action"]["request_id"]
        == c.intent.request_id
    )
    assert_no_write_or_pause(c)


def test_no_window_or_running_game_never_acquires_pause(tmp_path):
    c = case(tmp_path)
    c.service.provider._operator = None
    with pytest.raises(IntentError) as error:
        c.port.open(c.value)
    assert error.value.reason == "window_unavailable"
    c.service.provider._operator = c.operator
    c.state.frame["paused"] = False
    with pytest.raises(IntentError) as error:
        c.port.open(c.value)
    assert error.value.detail == "game_not_paused"
    assert_no_write_or_pause(c)


def test_target_generation_is_rechecked_after_issuing_quote(tmp_path):
    c = case(tmp_path)
    quote = quoted(c)
    c.witness.return_value["targets"][0]["generation"] = 4
    result = c.port.check(c.value, c.window, quote)
    assert (result["status"], result["reason"]) == (
        "target_gone",
        "market_target_generation_changed",
    )
    assert c.service.client.validate_constraint_candidate.call_count == 1
    assert_no_write_or_pause(c)


def test_target_owner_change_is_a_precise_terminal_rejection(tmp_path):
    c = case(tmp_path)
    quote = quoted(c)
    c.witness.return_value["targets"][0]["owner_country_id"] = 8
    result = c.port.check(c.value, c.window, quote)
    assert (result["status"], result["reason"]) == (
        "ownership_changed",
        "market_target_owner_changed",
    )
    assert_no_write_or_pause(c)


def test_concrete_production_submit_bypassing_core_invokes_zero_legacy_calls(tmp_path):
    c = case(tmp_path)
    quote = quoted(c)
    assert c.port.submit_if(
        {
            **c.value,
            "quote": quote,
            "write_enabled": True,
            "qualified": True,
            "proof_registry": {c.value["action_type"]: True},
        }
    ) == {
        "status": "build_unqualified",
        "reason": "conditional_submit_unqualified",
        "post_invoked": False,
    }
    assert_no_write_or_pause(c)


def test_distinct_controller_is_not_mistaken_for_actor(tmp_path):
    c = case(tmp_path)
    c.port.close(c.window)
    c.value["origin"]["controller_country_id"] = 8
    c.service.provider.context["controller_country_id"] = 8
    c.service.client.inspect_campaign_identity.side_effect = lambda: {
        "date": c.state.day,
        "raw_date": 42,
        "player_country_id": 8,
    }
    window = {**c.window, "scope_binding": c.value["origin"]}
    port = market.make_native_market_port(
        c.service,
        open_window=lambda _: window,
        check_window=c.gate,
        close_window=c.close,
        monotonic=lambda: 0,
    )
    assert port.open(c.value)["native_frame"]["country_id"] == 0
    assert (
        c.service.store.context.country_id == c.service.authority.actor_country_id == 0
    )
    assert_no_write_or_pause(c)


def test_actual_parent_executor_can_preview_quote_with_unknown_balance(tmp_path):
    from iag.harness.intent_ledger import IntentLedger
    from iag.harness.storage import HarnessStore
    from iag.stellaris.execution.intent_execution import IntentExecutor

    c = case(tmp_path)
    c.port.close(c.window)
    ledger = IntentLedger(HarnessStore(tmp_path / "harness.sqlite"))
    result = IntentExecutor(ledger, c.port, monotonic=lambda: 0).execute(c.intent)
    assert result["status"] == "quoted", result
    assert result["mode"] == "quote_only"
    assert result["write_enabled"] is False
    assert result["quote_count"] == 1
    assert result["send_right_reserved"] is False
    assert c.service.client.validate_constraint_candidate.call_count == 1
    assert_no_write_or_pause(c)
