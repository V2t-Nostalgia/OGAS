from types import SimpleNamespace as S
import pytest
from iag.stellaris.execution.windows_department import _station_price

@pytest.mark.parametrize('unit,count,total,expected', [
    ({'minerals':10000000},4,{'minerals':40000000},{'minerals':400}),
    ({'minerals':10000000},2,{'minerals':20000000},{'minerals':200}),
    ({'food':12500000},4,{'food':50000000},{'food':500}),
    ({'minerals':5000000},4,{'minerals':20000000},{'minerals':200}),
    ({},4,{},{}),
])
def test_current_unit_cost_times_exact_target_count_matches_engine_wrapper(unit,count,total,expected):
    quote=_station_price(S(native_cost=unit,native_cost_check=total),{'target_deposit_count':count})
    assert quote['price']==expected
    assert quote['price_status']=='current_engine_total'
    assert quote['price_target_count']==count
    assert quote['price_native_fixed']==total

@pytest.mark.parametrize('unit,total,count', [(None,None,4),({'minerals':10000000},None,4),
    ({'minerals':10000000},{'minerals':40000000},None),({'minerals':-1},{'minerals':-4},4)])
def test_missing_or_invalid_current_cost_stays_unknown(unit,total,count):
    quote=_station_price(S(native_cost=unit,native_cost_check=total),{'target_deposit_count':count})
    assert quote['price'] is None and quote['price_status']=='unknown'

def test_command_total_does_not_replace_disagreeing_primary_quote():
    quote=_station_price(S(native_cost={'minerals':10000000},native_cost_check={'minerals':30000000}),
                         {'target_deposit_count':4})
    assert quote['price'] is None and quote['price_status']=='engine_target_count_mismatch'
    assert 'price_schedule' not in quote


@pytest.mark.parametrize("count", [1, 2, 4])
def test_station_fleet_reserves_the_first_site_and_defers_the_rest(count):
    unit = {"minerals": 10000000, "alloys": 250000}
    quote = _station_price(S(native_cost=unit, native_cost_check={k: v * count for k, v in unit.items()}),
                           {"target_deposit_count": count})
    assert quote["price"] == {"minerals": 100 * count, "alloys": 2.5 * count}
    assert quote["price_schedule"] == {
        "order_count": count, "queued_count": count - 1,
        "unit": {"minerals": 100, "alloys": 2.5}, "due_now": {"minerals": 100, "alloys": 2.5},
        "due_on_start": {"minerals": 100 * (count - 1), "alloys": 2.5 * (count - 1)} if count > 1 else {},
    }
