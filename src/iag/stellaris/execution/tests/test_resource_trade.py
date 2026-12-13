from types import SimpleNamespace as S

import pytest
from pydantic import ValidationError

from iag.stellaris.state.state_index import WorldStateIndex
from iag.stellaris.execution import resource_trade as trade
from iag.stellaris.execution.product_actions import PRODUCT_ACTIONS


OFFER = "offer_trade_deal"
CANCEL = "cancel_trade_deal"
TARGET = dict(target_country_id=8, resource="minerals", amount=13, years=10)
ACTIVE = """0=
{
 first={
  country=0
  recipient=8
  monthly_resources={ minerals=13 }
 }
 second={ country=8 recipient=0 }
 length=10
}"""


def state(incoming="", deals=""):
    return """country=
{
0=
{
 relations_manager={ relation={ country=8 contact=yes } }
 modules={ standard_economy_module={ resources={ minerals=100 } } }
}
8=
{
 incoming_actions={ %s }
}
}
trade_deal=
{
%s
}
""" % (incoming, deals)


def receipt(action, target, old, new):
    saved = S(snapshot=S(index=WorldStateIndex(old)))
    posted = dict(department_effect_basis=trade.effect_basis(action, target, 0, saved), game_date="2262.03.02")
    save = dict(gamestate=new, date="2262.03.02", name="result", sha256="a"*64)
    return trade.read_effect(action, target, 0, save, posted)


@pytest.mark.parametrize("years,field", [(0, "resources"), (10, "monthly_resources")])
def test_exact_pending_terms_and_proposal_is_not_payment(years, field):
    target = {**TARGET, "years": years}
    incoming = """{ action_offer_trade_deal={
      trade_deal={ first={ country=0 recipient=8 reserve=yes %s={ minerals=13 } }
      second={ country=8 recipient=0 } %s }
      type=propose actor=0 recipient=8 id=1430240886786 } }""" % (field, "length=10" if years else "")
    entry = PRODUCT_ACTIONS[OFFER]
    assert not entry.default_enabled and not entry.presets
    assert trade.bindings(OFFER, target, 0, WorldStateIndex(state()))[0].text_value == (
        f"action_offer_trade_deal.8.minerals.13.{years}")
    assert receipt(OFFER, target, state(), state(incoming))["effect_stage"] == "trade_proposed"
    assert not receipt(OFFER, target, state(incoming), state(incoming))["verified"]
    for wrong in ({"years": 0 if years else 10}, {"amount": 14}, {"resource": "food"}):
        assert not receipt(OFFER, {**target, **wrong}, state(), state(incoming))["verified"]


def test_active_deal_and_cancel_require_exact_parties_and_new_effect():
    start = state(deals=ACTIVE)
    assert receipt(OFFER, TARGET, state(), start)["effect_stage"] == "monthly_trade_active"
    target = dict(deal_id=0, target_country_id=8)
    assert trade.bindings(CANCEL, target, 0, WorldStateIndex(start))[0].text_value == "action_cancel_trade_deal.8.0"
    assert receipt(CANCEL, target, start, state())["effect_stage"] == "trade_cancelled"
    killed = state(deals=ACTIVE.replace("length=10", "killed=yes\n length=10"))
    assert receipt(CANCEL, target, start, killed)["effect_stage"] == "trade_cancelled"
    assert not trade.candidates(CANCEL, S(actor=0, snapshot=S(index=WorldStateIndex(killed))), limit=2)["candidates"]
    assert not receipt(CANCEL, target, start, start)["verified"]
    with pytest.raises(ValueError):
        trade.bindings(CANCEL, target, 0, WorldStateIndex(start.replace("country=8", "country=9")))


@pytest.mark.parametrize("bad", [{"years": 1}, {"amount": -1}, {"amount": 0}, {"amount": True},
                                 {"resource": "minerals.13"}, {"resource": "influence"}, {"amount": 1.5}])
def test_trade_terms_are_not_coerced(bad):
    with pytest.raises(ValidationError):
        PRODUCT_ACTIONS[OFFER].spec.validate_target({**TARGET, **bad})
