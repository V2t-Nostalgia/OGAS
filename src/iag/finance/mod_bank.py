"""Bounded lab bank codec; the historical S-7 codec remains frozen.

Full object identities and authority stay in the durable sidecar. The 512 cells
are an independently checked financial projection, not a complete ledger backup.
"""
import hashlib
from copy import deepcopy
from decimal import Decimal as D
from iag.finance.ledger import LedgerError

def project(market,layout):
    """Bounded saved market state; opaque identities/auth remain in hashed sidecar."""
    ledger=market.ledger
    result={i:0 for i in range(512)}
    result.update({0:['off','active','draining','recovery_required'].index(market.state.status),
        1:market.state.version,2:ledger.active_branch,3:ledger.revision,4:market.revision,
        6:int(market.needs_reconciliation),7:len(market.invalid_orders),
        12:len(ledger.orders),13:len(ledger.fills),14:len(ledger.corporate_actions)})
    def reason(value):
        if value not in layout['reasons']:layout['reasons'].append(value)
        return layout['reasons'].index(value)+1
    result[5]=reason(market.state.reason)
    securities=list(ledger.securities)
    for i,sid in enumerate(securities):
        assert i<3
        s=ledger.securities[sid]
        result[8+i]=s.issued
        result[96+i*3]=ledger.accounts[s.issuer_account].country_ref
        result[97+i*3]=int(s.issuer_alive)
        result[112+i*4]=['active','halted','closing','delisted','defaulted'].index(s.status)
        result[113+i*4]=s.status_version
        result[114+i*4]=s.asset_pool_version
        result[115+i*4]=reason(s.status_reason)
    for aid,a in ledger.accounts.items():
        if a.kind in ('estate','escrow'):
            if aid not in layout['protected']:layout['protected'].append(aid)
            index=layout['protected'].index(aid)
            assert index<32
            result[16+index]=int(ledger.cash.get(aid,D(0))*1000)
        elif a.kind=='country':
            if aid not in layout['countries']:layout['countries'].append(aid)
            index=layout['countries'].index(aid)
            assert index<16
            for sindex,sid in enumerate(securities):
                result[48+index*3+sindex]=ledger.positions.get((aid,sid),__import__('iag.finance.ledger',fromlist=['Position']).Position()).custody
    for index,o in enumerate(ledger.orders.values()):
        assert index<16
        state=ledger.order_state(o.id)
        numbers=[ledger.accounts[o.account].country_ref,securities.index(o.security)+1,
            1 if o.side=='buy' else 2,o.quantity,int(o.limit_price*1000),state['filled'],state['cancelled'],
            int(o.id in market.invalid_orders)]
        numbers += [int(hashlib.sha256(o.source_request_id.encode()).hexdigest()[i:i+7],16)for i in range(0,28,7)]
        result.update({128+12*index+i:n for i,n in enumerate(numbers)})
    orders=list(ledger.orders)
    for index,f in enumerate(ledger.fills.values()):
        assert index<16
        numbers=[orders.index(f.order_id)+1,f.quantity,int(f.price*1000),int(f.price*f.quantity*1000)]
        numbers += [int(hashlib.sha256(f.id.encode()).hexdigest()[i:i+7],16)for i in (0,7)]
        result.update({320+6*index+i:n for i,n in enumerate(numbers)})
    for index,a in enumerate(ledger.corporate_actions.values()):
        assert index<16
        numbers=[['issue','burn','dividend','liquidation'].index(a.kind)+1,a.quantity,int(a.amount*1000),securities.index(a.security)+1]
        result.update({416+4*index+i:n for i,n in enumerate(numbers)})
    return result


def checked_project(market, layout):
    copied = deepcopy(layout)
    try:
        cells = project(market, copied)
    except (AssertionError, ValueError, KeyError) as exc:
        raise LedgerError("bank_capacity_or_mapping") from exc
    if any(type(v) is not int or not 0 <= v <= 2000000000 for v in cells.values()):
        raise LedgerError("bank_integer_range")
    return cells, copied


def verify(market, layout, state, *, branch, sequence, cash_countries=None, bank_slots=None):
    """Restore the full projection, or check only an explicit batch's effects."""
    cells, actual_layout = checked_project(market, layout)
    variables = state['anchor_variables']
    slots = set(cells) if bank_slots is None else set(bank_slots)
    if any(v != int(v) for k,v in variables.items() if k.startswith('ogas_fin_v4_b')
           and k[13:].isdigit() and (bank_slots is None or int(k[13:]) in slots)):
        raise LedgerError('bank_noninteger_cell')
    observed = {int(k[13:]): int(v) for k, v in variables.items()
                if k.startswith('ogas_fin_v4_b') and k[13:].isdigit()
                and (bank_slots is None or int(k[13:]) in slots)}
    expected = {slot:cells[slot] for slot in slots}
    if (len(state['anchors']) != 1 or observed != expected or actual_layout != layout or
        variables.get('ogas_fin_v4_branch') != branch or variables.get('ogas_fin_v4_seq') != sequence or
        variables.get('ogas_fin_v4_result') != 0):
        raise LedgerError("bank_save_mismatch")
    for aid, account in market.ledger.accounts.items():
        if account.kind != 'country':
            continue
        if cash_countries is not None and account.country_ref not in cash_countries:
            continue
        country = state['countries'].get(account.country_ref)
        if country is None or country.get('energy') != market.ledger.cash.get(aid, D(0)):
            raise LedgerError("bank_cash_mismatch")
    return cells
