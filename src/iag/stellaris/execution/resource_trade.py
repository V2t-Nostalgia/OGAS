"""A player offers one resource to a contacted country or cancels an identified deal."""
from decimal import Decimal

from iag.stellaris.state.department_action_facts import saved_stockpile
from iag.stellaris.state.fleet_profiles import direct_bare_scalar, optional_section
from iag.stellaris.state.state_index import WorldStateIndex
from .action_registry import CancelTradeDealTarget, OfferTradeDealTarget
from .native_runtime import NativeProbeBinding
from .player_diplomacy_receipts import _queue, relation
from .save_reconciliation import _evidence


def _deals(index, actor):
    for key, raw in index.optional_numeric_map("trade_deal").items():
        # The same-frame save retains the global record after removing both
        # countries' references. It is no longer an active trade.
        if not raw or direct_bare_scalar(raw, "killed") == "yes":
            continue
        first, second = (optional_section(raw, field) for field in ("first", "second"))
        a, b = (direct_bare_scalar(side, "country") for side in (first, second))
        if str(actor) in (a, b) and str(a).isdigit() and str(b).isdigit():
            yield key, int(b if a == str(actor) else a), first if a == str(actor) else second, raw


def _pending(country, actor, target):
    recipient, years = target["target_country_id"], target["years"]
    for key, incoming in _queue(country, "incoming_actions", "action_offer_trade_deal", actor, recipient):
        deal = dict(incoming.get("trade_deal", ()))
        first, second = (dict(deal.get(name, ())) for name in ("first", "second"))
        if (incoming.get("type") != "propose" or deal.get("length", "0") != str(years)
                or first.get("country") != str(actor) or first.get("recipient") != str(recipient)
                or second != {"country": str(recipient), "recipient": str(actor)}):
            continue
        resource_key = "monthly_resources" if years else "resources"
        if set(first) - {"country", "recipient", "reserve", resource_key}:
            continue
        rows = first.get(resource_key, ())
        if len(rows) == 1 and rows[0][0] == target["resource"] and Decimal(rows[0][1]) == target["amount"]:
            yield key


def _facts(index, actor, target):
    recipient = target["target_country_id"]
    countries = index.optional_numeric_map("country")
    if actor == recipient or not countries.get(actor) or not countries.get(recipient):
        return {}
    if "deal_id" in target:
        return {"active": any(i == target["deal_id"] and other == recipient
                              for i, other, _, _ in _deals(index, actor))}
    resource = target["resource"]
    source = saved_stockpile(countries[actor])
    if source is None:
        return {}
    terms = [key for key, other, side, raw in _deals(index, actor)
             if other == recipient and target["years"]
             and direct_bare_scalar(raw, "length") == str(target["years"])
             and Decimal(direct_bare_scalar(optional_section(side, "monthly_resources"), resource) or 0)
             == target["amount"]]
    return {"source": str(source.get(resource, 0)), "pending": sorted(_pending(countries[recipient], actor, target)),
            "monthly": sorted(terms), "contact": direct_bare_scalar(
                relation(countries[actor], recipient) or "", "contact") == "yes"}


def _available(facts, target):
    return (facts.get("active", False) if "deal_id" in target else
            facts.get("contact", False) and Decimal(facts["source"]) >= target["amount"])


def candidates(action, saved, *, limit, target=None, lots=1, where=None):
    index, actor = saved.snapshot.index, saved.actor
    model = OfferTradeDealTarget if action == "offer_trade_deal" else CancelTradeDealTarget
    if target is not None:
        inputs = (model.model_validate(target).model_dump(mode="json"),)
    elif action == "cancel_trade_deal":
        inputs = ({"target_country_id": other, "deal_id": key} for key, other, _, _ in _deals(index, actor))
    else:
        # Quantity and duration belong to the caller. Never fabricate a gift.
        inputs = ()
    rows = []
    for params in inputs:
        if where and any(params.get(k) != v for k, v in where.items()):
            continue
        state = _facts(index, actor, params)
        if _available(state, params):
            rows.append({"parameters": params, "evidence": {"source": "trade_parties",
                         "eligibility": "requires_current_engine"}})
        if len(rows) > limit:
            break
    return {"candidates": rows[:limit], "truncated": len(rows) > limit}


def bindings(action, target, owner, index, catalog=None):
    if not _available(_facts(index, owner, target), target):
        raise ValueError("Trade parties, available resources or agreement changed.")
    suffix = (str(target["deal_id"]) if action == "cancel_trade_deal" else
              f"{target['resource']}.{target['amount']}.{target['years']}")
    return (NativeProbeBinding(field="action", storage_kind="diplomatic_proposal", reference_type="", value=0,
            text_value=f"action_{action}.{target['target_country_id']}.{suffix}"),)


def effect_basis(action, target, owner, saved, **proof):
    return {**proof, "owner": owner, "target": target, "before": _facts(saved.snapshot.index, owner, target)}


def read_effect(action, target, owner, save, posted):
    basis = posted.get("department_effect_basis") or {}
    before = basis.get("before") if (basis.get("owner"), basis.get("target")) == (owner, target) else {}
    after = _facts(save.get("index") or WorldStateIndex(save["gamestate"]), owner, target)
    stage = "unconfirmed"
    if before and after and _available(before, target):
        if action == "cancel_trade_deal":
            if not after["active"]:
                stage = "trade_cancelled"
        elif set(after["pending"]) - set(before["pending"]):
            stage = "trade_proposed"
        elif target["years"]:
            if set(after["monthly"]) - set(before["monthly"]):
                stage = "monthly_trade_active"
    evidence = _evidence(save, posted, target, {"before": before, "after": after},
                         True if stage != "unconfirmed" else None, stage)
    if evidence["verified"]:
        evidence["effect_stage"] = stage
    return evidence
