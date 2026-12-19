"""Monthly order configuration; future market settlement is a separate effect."""
from typing import Annotated, Literal
from pydantic import ConfigDict, Field
from iag.core.contracts import FrozenContract
from iag.core.campaign_strategy import game_date_parts
from iag.stellaris.game_knowledge import parse_clausewitz
from iag.stellaris.state.state_index import WorldStateIndex
from .native_runtime import NativeProbeBinding, NativeRuntimeParameter
from .monthly_trade_t378_profile import DIRECTIONS

I32 = Annotated[int, Field(ge=0, le=0x7FFFFFFF)]


class MonthlyTradeTargetT378(FrozenContract):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    resource_key: Annotated[str, Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_]+$")]
    direction: Literal["buy", "sell"]
    amount: I32  # Semantic zero cancels; the remove command receives the old tuple.
    price_limit: Annotated[int, Field(ge=-1, le=0x7FFFFFFF)]
    trade_id: I32 | None = None

    def model_dump(self, **kwargs):
        kwargs.setdefault("exclude_none",True)
        return super().model_dump(**kwargs)


def target_data(target):
    return MonthlyTradeTargetT378.model_validate(target).model_dump(mode="json", exclude_none=True)


def _one(rows, key):
    found=[v for k,v in rows if k==key]
    return found[0] if len(found)==1 else None


def _integer(value, minimum=0):
    if not isinstance(value,str):
        return None
    try:
        number=int(value)
    except ValueError:
        return None
    return number if str(number)==value and minimum<=number<=0x7FFFFFFF else None


def read_orders(index, owner):
    raw=index.optional_section("market")
    if not raw or owner not in index.optional_numeric_map("country"):
        return None
    market=parse_clausewitz(raw,preserve_anonymous=True)
    lists=[v for k,v in market if k=="monthly_trades"]
    if not lists:
        # Writer omits an empty vector. The market's serialized ID counter
        # distinguishes a present empty market from an unavailable read.
        return [] if _integer(_one(market,"next_monthly_trade_item_id")) is not None else None
    if len(lists)!=1 or not isinstance(lists[0],list):
        return None
    output=[]
    for key,item in lists[0]:
        if key!="__block__" or not isinstance(item,list):
            return None
        trade=_one(item,"trade_data")
        if not isinstance(trade,list):
            return None
        country=_one(trade,"country")
        if not isinstance(country,str) or not country.isdecimal():
            return None
        if int(country)!=owner:
            continue
        direction={"market_buy":"buy","market_sell":"sell"}.get(_one(trade,"trade_type"))
        resource=_one(trade,"resource")
        amount,price,identity=(_integer(_one(item,"amount")), _integer(_one(item,"price"),-1),
                               _integer(_one(item,"id")))
        if direction is None or not isinstance(resource,str) or None in (amount,price,identity):
            return None
        output.append(dict(resource_key=resource,direction=direction,amount=amount,
                           price_limit=price,trade_id=identity))
    return output


def command_for(target):
    t=target_data(target)
    return ("remove_monthly_trade_command" if t["amount"]==0 else
            "update_monthly_trade_command" if "trade_id" in t else "add_monthly_trade_command")


def parameters(action):
    return (
        NativeRuntimeParameter(name="resource_key",type="string",required=True,maximum_length=128,description="Current resource definition key"),
        NativeRuntimeParameter(name="direction",type="string",required=True,maximum_length=4,description="buy or sell"),
        NativeRuntimeParameter(name="amount",type="int32",required=True,minimum=0,maximum=0x7FFFFFFF,description="Monthly native integer quantity; zero cancels the selected order"),
        NativeRuntimeParameter(name="price_limit",type="int32",required=True,minimum=-1,maximum=0x7FFFFFFF,description="Native serialized integer price threshold; -1 retains the engine unset sentinel"),
        NativeRuntimeParameter(name="trade_id",type="int32",required=False,minimum=0,maximum=0x7FFFFFFF,description="Actual saved monthly order ID for update/cancellation"),
    )


def candidates(action,saved,*,target=None,limit=16,lots=1,where=None,definition_key=None,resource_key=None,**query):
    if action!="set_monthly_trade" or type(limit) is not int or not 1<=limit<=128 or lots!=1:
        raise ValueError("Unsupported monthly order query")
    if resource_key is not None:
        raise ValueError("Use resource_key in the semantic monthly target")
    where=where or {}
    if any(k not in MonthlyTradeTargetT378.model_fields for k in where):
        raise ValueError("Unknown monthly target field")
    current=read_orders(saved.snapshot.index,saved.actor) if saved.same_version else None
    rows=[]
    if current is not None:
        if target is not None:
            t=target_data(target)
            existing=[r for r in current if r["resource_key"]==t["resource_key"] and r["direction"]==t["direction"]]
            if "trade_id" in t:
                existing=[r for r in existing if r["trade_id"]==t["trade_id"]]
            if len(existing)==1:
                t["trade_id"]=existing[0]["trade_id"]
                proposed=[t]
            elif not existing and t["amount"]>0 and "trade_id" not in t:
                rules=getattr(getattr(saved,"rules",None),"index",None)
                keys=[] if rules is None else [n.key for _,n in rules.effective_roots("strategic_resources")]
                proposed=[t] if t["resource_key"] in keys else []
            else:
                proposed=[]
        else:
            proposed=[t for row in current for t in (row,{**row,"amount":0})]
        for t in proposed:
            if any(t.get(k)!=v for k,v in where.items()) or definition_key is not None and t["resource_key"]!=definition_key:
                continue
            rows.append({"parameters":t,"evidence":{"source":"market.monthly_trades.trade_data.country",
                         "setup_cost":None,"future_settlement_cost":None}})
    return {"schema":"saved_department_candidates.v1","action_type":action,
            "status":"observed" if current is not None else "monthly_orders_unavailable",
            "snapshot_id":saved.visible["snapshot_id"],"game_date":saved.visible["game_date"],
            "authority":"saved_candidate_requires_current_native_validation","candidates":rows[:limit],
            "truncated":len(rows)>limit,"scan_rows":len(current or []),"scan_truncated":False}


def bindings(action,target,owner,index,catalog=None):
    t=target_data(target);current=read_orders(index,owner)
    if current is None:
        raise ValueError("Actual actor monthly order list unavailable")
    matches=[r for r in current if r["resource_key"]==t["resource_key"] and r["direction"]==t["direction"]]
    if "trade_id" in t:
        old=next((r for r in matches if r["trade_id"]==t["trade_id"]),None)
        if old is None:
            raise ValueError("Actual saved monthly order ID/resource/direction does not match")
    else:
        old=None
        if matches or t["amount"]==0:
            raise ValueError("Quote the actual saved order ID before updating/cancelling")
    payload=old if t["amount"]==0 else t
    def integer(field,value):
        return NativeProbeBinding(field=field,storage_kind="i32",reference_type="",value=value&0xFFFFFFFF)
    return (NativeProbeBinding(field="country",storage_kind="ref",reference_type="CCountry",value=owner),
            NativeProbeBinding(field="resource",storage_kind="definition_pointer",reference_type="",value=0,text_value=t["resource_key"]),
            integer("trade_type",DIRECTIONS[t["direction"]]),integer("amount",payload["amount"]),
            integer("price",payload["price_limit"]),integer("id",t.get("trade_id",-1)))


def basis(action,target,owner,saved,**proof):
    return {"schema":"ogas.monthly_trade.t378.v1","owner":owner,"target":target_data(target),
            "before":read_orders(saved.snapshot.index,owner)}


def read_effect(action,target,owner,save,posted):
    from .save_reconciliation import _evidence
    t=target_data(target);proof=posted.get("department_effect_basis") or {}
    after=read_orders(save.get("index") or WorldStateIndex(save["gamestate"]),owner)
    before=proof.get("before");verified=None
    dates=game_date_parts(posted["game_date"]),game_date_parts(save["date"])
    if (proof.get("schema")=="ogas.monthly_trade.t378.v1" and proof.get("owner")==owner
            and proof.get("target")==t and isinstance(before,list) and after is not None
            and all(dates) and dates[1]>=dates[0]):
        if t["amount"]==0:
            if any(r["trade_id"]==t.get("trade_id") for r in before) and not any(r["trade_id"]==t.get("trade_id") for r in after):
                verified=True
        else:
            old_ids={r["trade_id"] for r in before}
            if any(all(r[k]==t[k] for k in ("resource_key","direction","amount","price_limit")) and
                   (r["trade_id"]==t["trade_id"] if "trade_id" in t else r["trade_id"] not in old_ids) for r in after):
                verified=True
    return _evidence(save,posted,t,{"monthly_orders_before":before,"monthly_orders_after":after},
                     verified,"monthly_order_configuration_present" if verified else "monthly_order_unconfirmed")


def quote_data(validation):
    # An instant-market price is not the setup fee or a future monthly debit.
    total=validation.native_cost
    return {"price":None if total is None else {k:v/100000 for k,v in total.items()},
            "price_native_fixed":total,"price_scale":100000,
            "price_status":"unknown" if total is None else "current_engine",
            "price_basis":"monthly_order_setup_only","future_settlement_cost":None,
            "future_settlement_status":"unknown_until_engine_settlement"}


def descriptor_row():
    p="iag.stellaris.execution.monthly_trade_t378:"
    return dict(action_type="set_monthly_trade",role="economy",command="add_monthly_trade_command",
        native_commands=("add_monthly_trade_command","update_monthly_trade_command","remove_monthly_trade_command"),
        native_class="CAddMonthlyTradeCommand",semantic_model="MonthlyTradeTargetT378",
        name_zh="设置月度市场交易",name_en="Set monthly market trade",
        description_zh="按资源、买卖方向、数量和原生整数价限建立或修改月单；数量为零取消所选月单。",
        description_en="Create/update a monthly order; amount zero cancels the selected saved order.",
        actor_field="country",authorization_group="economy",presets=(),default_enabled=False,
        semantic_candidate_filters=True,optional_parameters=("trade_id",),native_resource_quote=True,
        builds=("sha256:acacab222b23eac42b350ce6f0eb951b036cde3c6f282625dee33b2b3e710f38",),
        desktop_evidence_builds=(),desktop_quote_verified_builds=(),parameters=p+"parameters",
        candidate_source=p+"candidates",binding_builder=p+"bindings",effect_basis=p+"basis",effect_reader=p+"read_effect")
