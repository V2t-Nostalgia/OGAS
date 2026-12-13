"""Prepared UNRUN. Nonempty records below are synthetic Writer-shaped fixtures."""
import json
from pathlib import Path
from types import SimpleNamespace
import pytest
from iag.stellaris.execution import monthly_trade_t378 as monthly


class Index:
    def __init__(self,body=None):
        self.body=body
    def optional_section(self,name):
        return self.body if name=="market" else ""
    def optional_numeric_map(self,name):
        return {7:"unit actor"} if name=="country" else {}


def market(amount=37,price=60,identity=19,country=7):
    return f'''next_monthly_trade_item_id=20
monthly_trades={{{{trade_data={{trade_type=market_buy resource="minerals" country={country}}}
amount={amount} price={price} id={identity}}}}}'''


def test_serialized_anonymous_trade_and_full_owner():
    assert monthly.read_orders(Index(market()),7)==[dict(
        resource_key="minerals",direction="buy",amount=37,price_limit=60,trade_id=19)]
    assert monthly.read_orders(Index(market(country=8)),7)==[]
    assert monthly.read_orders(Index("next_monthly_trade_item_id=0"),7)==[]
    assert monthly.read_orders(Index(""),7) is None


def test_cancel_submits_old_whole_tuple_not_semantic_zero():
    target=dict(resource_key="minerals",direction="buy",amount=0,price_limit=-1,trade_id=19)
    values={r.field:r.value for r in monthly.bindings("set_monthly_trade",target,7,Index(market()))}
    assert values["amount"]==37 and values["price"]==60 and values["id"]==19
    assert monthly.command_for(target)=="remove_monthly_trade_command"
    with pytest.raises(ValueError,match="does not match"):
        monthly.bindings("set_monthly_trade",{**target,"trade_id":20},7,Index(market()))


@pytest.mark.parametrize("amount,price",[(1,-1),(137,250)])
def test_create_and_update_keep_native_integer_quantity_price(amount,price):
    t=dict(resource_key="minerals",direction="buy",amount=amount,price_limit=price)
    assert monthly.command_for(t)=="add_monthly_trade_command"
    b={v.field:v.value for v in monthly.bindings("set_monthly_trade",t,7,Index("next_monthly_trade_item_id=0"))}
    assert b["amount"]==amount and b["price"]==(price&0xFFFFFFFF) and b["id"]==0xFFFFFFFF
    resource = monthly.bindings("set_monthly_trade",t,7,Index("next_monthly_trade_item_id=0"))[1]
    assert resource.storage_kind == "definition_pointer" and resource.reference_type == ""
    assert resource.text_value == "minerals"
    t["trade_id"]=19
    assert monthly.command_for(t)=="update_monthly_trade_command"
    with pytest.raises(ValueError,match="Quote the actual"):
        monthly.bindings("set_monthly_trade",{k:v for k,v in t.items() if k!="trade_id"},7,Index(market()))


def test_future_settlement_is_not_an_instant_market_quote():
    result=monthly.quote_data(SimpleNamespace(native_cost=None))
    assert result["price"] is None and result["future_settlement_cost"] is None
    assert result["price_status"]=="unknown"
    assert result["price_basis"]=="monthly_order_setup_only"


def test_effect_declares_order_configuration_only(monkeypatch):
    t=dict(resource_key="minerals",direction="buy",amount=45,price_limit=80,trade_id=19)
    old=monthly.read_orders(Index(market()),7)
    posted={"game_date":"2200.01.01","department_effect_basis":{
        "schema":"ogas.monthly_trade.t378.v1","owner":7,"target":t,"before":old}}
    save={"name":"synthetic","sha256":"unit","date":"2200.01.01","gamestate":"synthetic"}
    monkeypatch.setattr(monthly,"WorldStateIndex",lambda _:Index(market(amount=45,price=80)))
    assert monthly.read_effect("set_monthly_trade",t,7,save,posted)["verified"] is True
    monkeypatch.setattr(monthly,"WorldStateIndex",lambda _:Index(""))
    assert monthly.read_effect("set_monthly_trade",t,7,save,posted)["verified"] is None


def test_factory_owned_population_layout_requires_exact_overlay():
    from iag.stellaris.execution.monthly_trade_t378_layout import population_complete
    out=Path(__file__).resolve().parents[5]/"../../../.ogas-team/theaters/actions/S-12/W6-thrift-monthly"
    row=json.loads((out/"SDK_OVERLAY.json").read_text())["commands"][0]
    assert population_complete(row,"windows-x64")
    changed={**row,"fields":[{**f,"definition_type":"CCountry"} if f["name"]=="resource" else f for f in row["fields"]]}
    assert not population_complete(changed,"windows-x64")
    assert not population_complete({**row,"monthly_trade_t378_sha256":"wrong"},"windows-x64")


def test_descriptor_admits_three_commands_and_loads_complete_tool_table():
    from iag.stellaris.execution.product_actions import PRODUCT_ACTIONS, hook
    from iag.stellaris.execution.action_registry import builtin_action_registry
    from iag.stellaris.execution.native_runtime import NativeRuntimeTool
    from iag.stellaris.execution.windows_department import scope_for
    row = PRODUCT_ACTIONS["set_monthly_trade"]
    assert row.default_enabled is False and row.managed_migrated is False and row.presets == ()
    assert set(row.native_commands) == {"add_monthly_trade_command",
        "update_monthly_trade_command", "remove_monthly_trade_command"}
    registry = builtin_action_registry()
    for action, entry in PRODUCT_ACTIONS.items():
        if entry.route != "windows_department":
            continue
        NativeRuntimeTool(action_type=action, action_version=1, application_id=entry.application,
            description=entry.description_en, risk_class=registry.get(action).risk_class,
            verification_state="build_validation_pending", parameters=hook(entry.parameters)(action),
            candidate_validation_required=True, verification_scope=scope_for(action))
