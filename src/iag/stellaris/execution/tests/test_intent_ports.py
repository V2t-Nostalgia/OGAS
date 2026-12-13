"""Closed production boundary and server-issued quote binding."""
from copy import deepcopy
from unittest.mock import Mock

import pytest

from iag.stellaris.execution.intent_ports import (
    PRODUCTION_PROOF_REGISTRY,
    ExecutionPort,
    ReadOnlyQuote,
    make_production_closed_port,
)


def port_case(reply=None):
    intent = {"intent_id": "I", "amount": {"lots": 1}}
    window = {"window_id": "W", "permit_id": "P"}
    quote = {"quote_id": "Q", "window_id": "W", "debits_fixed": {"trade": 1}}
    mapping = {"offer": {"instance_id": "server-only"}, "prepared_action": {"request_id": "R"}}
    close = Mock()
    quote_current = Mock(return_value=ReadOnlyQuote(quote, mapping) if reply is None else reply)
    check = Mock(side_effect=lambda _intent, _window, stored: {"status": "quoted", "quote": stored})
    port = make_production_closed_port(open_window=lambda _: window, quote_current=quote_current,
                                       check_current=check, close_window=close)
    return port, intent, port.open(intent), close, quote_current, check


def test_server_mapping_is_private_copied_and_released_with_window():
    port, intent, window, close, query, check = port_case()
    assert isinstance(port, ExecutionPort)
    result = port.quote(intent, window, attempt_id="A", deadline=2)
    assert result["status"] == "quoted"
    assert "server_mapping" not in result
    assert "server-only" not in str(result)
    mapping = port.server_mapping("Q")
    mapping["prepared_action"]["request_id"] = "client"
    assert port.server_mapping("Q")["prepared_action"]["request_id"] == "R"
    assert port.check(intent, window, result["quote"]) == result
    assert query.call_count == check.call_count == 1
    port.close(window)
    port.close(window)
    close.assert_called_once_with(window)
    with pytest.raises(KeyError):
        port.server_mapping("Q")


@pytest.mark.parametrize("attack", ["invented", "price", "bool_price", "proof"])
def test_client_quote_json_is_not_proof(attack):
    port, intent, window, _, _, check = port_case()
    quote = port.quote(intent, window, attempt_id="A", deadline=2)["quote"]
    if attack == "invented":
        quote["quote_id"] = "client"
    elif attack == "price":
        quote["debits_fixed"]["trade"] = 0
    elif attack == "bool_price":
        quote["debits_fixed"]["trade"] = True
    else:
        quote["native_validation"] = {"native_is_valid": True, "submitted": False}
    assert port.check(intent, window, quote)["reason"] == "quote_not_server_issued"
    check.assert_not_called()


@pytest.mark.parametrize("changed", ["intent", "window"])
def test_bound_intent_and_window_cannot_be_replaced(changed):
    port, intent, window, _, query, _ = port_case()
    if changed == "intent":
        intent["amount"]["lots"] = True
    else:
        window["permit_id"] = "new-permit"
    result = port.quote(intent, window, attempt_id="A", deadline=2)
    assert result["status"] == "scope_denied"
    query.assert_not_called()


@pytest.mark.parametrize("action", ["market_buy_resource", "market_sell_resource", "move_fleet", "client_action"])
def test_production_submit_always_refuses_even_when_core_is_bypassed(action):
    port, *_ = port_case()
    result = port.submit_if({"action_type": action, "write_enabled": True,
        "proof": {"qualified": True}, "native_is_valid": True,
        "production_proof_registry": {action: True}})
    assert result == {"status": "build_unqualified", "reason": "conditional_submit_unqualified",
                      "post_invoked": False}
    assert port.write_enabled is False


def test_registry_has_no_configuration_or_mutable_backing():
    port, *_ = port_case()
    assert not PRODUCTION_PROOF_REGISTRY and port.proof_registry is PRODUCTION_PROOF_REGISTRY
    with pytest.raises(TypeError):
        port.proof_registry["market_buy_resource"] = True
    with pytest.raises(AttributeError):
        port.write_enabled = True
    with pytest.raises(AttributeError):
        port.proof_registry = {"move_fleet": True}
    assert port.submit_if({"write_enabled": True})["post_invoked"] is False


@pytest.mark.parametrize("reply,expected", [
    ({"status": "refreshable", "reason": "quote_expired", "post_invoked": False}, "refreshable"),
    ({"status": "refreshable", "reason": "actor_changed", "post_invoked": False}, "quote_unavailable"),
    ({"status": "refreshable", "reason": "quote_expired"}, "quote_unavailable"),
    ({"status": "scope_denied", "reason": "revoked", "post_invoked": False}, "scope_denied"),
])
def test_only_proven_pre_send_expiry_is_refreshable_without_adapter_retry(reply, expected):
    port, intent, window, _, query, _ = port_case(reply)
    assert port.quote(intent, window, attempt_id="A", deadline=2)["status"] == expected
    assert query.call_count == 1


def test_check_cannot_substitute_a_different_quote():
    port, intent, window, _, _, check = port_case()
    quote = port.quote(intent, window, attempt_id="A", deadline=2)["quote"]
    changed = deepcopy(quote)
    changed["quote_id"] = "replacement"
    check.side_effect = None
    check.return_value = {"status": "quoted", "quote": changed}
    assert port.check(intent, window, quote)["reason"] == "check_replaced_quote"
