from iag.stellaris.state.department_action_facts import market_counter
from iag.stellaris.state.state_index import WorldStateIndex


def state(full_ref=16777218):
    return WorldStateIndex(f"""
country={{
    {full_ref}={{ name={{ key="Managed" }} }}
    0={{ name={{ key="Player" }} }}
}}
market={{
    resources_sold={{ country=0 amount={{ 0 0 700 }} country=2 amount={{ 0 0 100 }} }}
}}
""")


def test_market_counter_joins_slot_only_after_full_actor_resolution():
    index = state()
    assert market_counter(index, 16777218, "sold", 2) == 100
    assert market_counter(index, 0, "sold", 2) == 700


def test_market_counter_does_not_resolve_a_stale_country_generation():
    index = state(33554434)
    assert market_counter(index, 16777218, "sold", 2) is None
    assert market_counter(index, 33554434, "sold", 2) == 100
