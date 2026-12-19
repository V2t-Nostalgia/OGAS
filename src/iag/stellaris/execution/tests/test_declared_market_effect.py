"""D047: a market receipt checks its own declared transaction."""
import pytest

from iag.stellaris.execution.department_save_effects import department_transition


@pytest.mark.parametrize('opposite_after', [0, 100])
def test_other_market_direction_does_not_veto_declared_purchase(opposite_after):
    before={'amount':19500,'resource_stock':'1810.27042','currency_stock':'11130.45851','opposite_counter':0}
    after={'amount':19600,'resource_stock':'1910.27042','currency_stock':'10999.16310','opposite_counter':opposite_after}
    basis={'units_per_lot':100,'market_currency':'trade','same_game_day':True}
    assert department_transition('market_buy_resource',{'resource_key':'minerals','lots':1},0,
                                 before,after,basis,None) is True


def test_declared_purchase_still_needs_the_declared_amount():
    before={'amount':19500,'resource_stock':'1810','currency_stock':'11130','opposite_counter':0}
    after={'amount':19550,'resource_stock':'1860','currency_stock':'11064','opposite_counter':0}
    basis={'units_per_lot':100,'market_currency':'trade','same_game_day':True}
    assert department_transition('market_buy_resource',{'resource_key':'minerals','lots':1},0,
                                 before,after,basis,None) is None


def test_quote_and_receipt_use_the_resource_lot_size():
    from types import SimpleNamespace
    from iag.rules.saved_department_actions import SavedDepartmentCandidates
    from iag.stellaris.execution.department_save_effects import department_transition
    for resource, units in (("alloys", 25), ("consumer_goods", 50), ("rare_crystals", 10)):
        row = dict(resource_counter_ordinal=4, units_per_lot=units)
        rules = SimpleNamespace(market_counter_definitions={resource: row})
        saved = SimpleNamespace(rules=rules)
        target = dict(resource_key=resource, lots=2)
        for action in ("market_buy_resource", "market_sell_resource"):
            proof = SavedDepartmentCandidates.effect_proof(saved, action, target)
            assert proof["units_per_lot"] == units
            assert department_transition(action, target, 0, {"amount": 0}, {"amount": units * 2},
                                         proof, (2200, 1, 1)) is True
            assert department_transition(action, target, 0, {"amount": 0}, {"amount": 200},
                                         proof, (2200, 1, 1)) is None
