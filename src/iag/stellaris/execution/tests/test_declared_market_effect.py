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
