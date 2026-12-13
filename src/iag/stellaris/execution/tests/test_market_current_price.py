"""Market price projection tests: exact engine totals, lot-size correctness,
buy/sell expense semantics, no estimates or fallback prices."""
from types import SimpleNamespace as S

import pytest

from iag.stellaris.execution.native_runtime import NativeMarketQuote
from iag.stellaris.execution.windows_department import _market_price


def _quote(**overrides):
    values = dict(resource_key="energy", direction="buy", lots=3,
                  quantity_fixed=30000000, currency_key="trade",
                  total_fixed=39780000, ui_price=398, credit_fixed=None)
    values.update(overrides)
    return NativeMarketQuote(**values)


def test_buy_expense_is_exact_currency_total():
    quote = _market_price(S(native_market_quote=_quote()))
    assert quote["price"] == {"trade": 397.8}
    assert quote["price_status"] == "current_engine"
    assert quote["price_native_fixed"] == {"trade": 39780000}
    assert quote["price_currency_key"] == "trade"
    assert quote["price_direction"] == "buy"
    assert quote["price_lots"] == 3
    assert quote["price_ui_display"] == 398


def test_buy_ui_ceil_is_exposed_alongside_exact_total():
    # 140.39468 trade exact buys display as -141 on the market button.
    quote = _market_price(S(native_market_quote=_quote(
        lots=1, quantity_fixed=10000000, total_fixed=14039468, ui_price=141)))
    assert quote["price"] == {"trade": 140.39468}
    assert quote["price_ui_display"] == 141


def test_sell_expense_is_resource_quantity_and_proceeds_are_separate():
    quote = _market_price(S(native_market_quote=_quote(
        resource_key="food", direction="sell", lots=1, quantity_fixed=10000000,
        total_fixed=5332138, ui_price=53, credit_fixed=5300000)))
    assert quote["price"] == {"food": 100.0}
    assert quote["price_native_fixed"] == {"food": 10000000}
    assert quote["price_proceeds_exact_native_fixed"] == {"trade": 5332138}
    assert quote["price_proceeds"] == {"trade": 53.32138}
    assert quote["price_proceeds_credit_native_fixed"] == {"trade": 5300000}
    assert quote["price_proceeds_credit"] == {"trade": 53.0}
    assert quote["price_proceeds_credit_basis"] == "ordinary_country_without_active_resource_converter"


def test_lot_quantity_uses_recovered_base_amount_not_100():
    # Alloys trade in lots of 25 units: 1 lot = 2,500,000 fixed-point units.
    quote = _market_price(S(native_market_quote=_quote(
        resource_key="alloys", lots=1, quantity_fixed=2500000, total_fixed=13000000,
        ui_price=130)))
    assert quote["price_quantity_per_lot_native_fixed"] == 2500000
    assert quote["price_quantity_per_lot_native_fixed"] != 100 * 100000
    assert quote["price_quantity_total_native_fixed"] == 2500000


def test_missing_quote_stays_unknown_without_estimates():
    quote = _market_price(S(native_market_quote=None))
    assert quote["price"] is None
    assert quote["price_status"] == "unknown"
    assert quote["market_quote"] is None


def test_currency_key_is_never_hardcoded():
    quote = _market_price(S(native_market_quote=_quote(currency_key="energy")))
    assert quote["price_currency_key"] == "energy"
    assert quote["price"] == {"energy": 397.8}


def test_quote_model_rejects_bad_scale():
    with pytest.raises(Exception):
        NativeMarketQuote(resource_key="energy", direction="buy", lots=1,
                          quantity_fixed=10000000, currency_key="trade",
                          total_fixed=10000000, ui_price=100, scale=1000)


def test_quote_model_rejects_zero_lots():
    with pytest.raises(Exception):
        _quote(lots=0)


def test_full_quote_payload_exposed():
    raw = _quote()
    quote = _market_price(S(native_market_quote=raw))
    assert quote["market_quote"] == raw.model_dump(mode="json")
    assert quote["market_quote"]["scale"] == 100000
    assert quote["price_basis"] == "current_engine_calc_resource_price_for_amount_whole_order"
