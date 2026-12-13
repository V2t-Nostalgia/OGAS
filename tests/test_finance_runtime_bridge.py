"""Real S-3 arithmetic fixture through lifecycle, Native port and save adapters."""
from copy import deepcopy
from dataclasses import replace
from decimal import Decimal as D
from pathlib import Path
import runpy

import pytest

from iag.finance.ledger import Ledger, LedgerError
from iag.finance.mod_bank import checked_project, verify
from iag.finance.market import Market
from iag.platform.finance_runtime import BUILD, FinanceRuntimeBridge, scope_fields

Rig = runpy.run_path(str(Path(__file__).with_name('test_finance_platform.py')))['Rig']


def saved(book, layout, sequence=1, branch=1):
    cells, layout = checked_project(book, layout)
    return {'anchors': [59], 'sha256': 'e'*64, 'campaign_id':book.ledger.campaign,
        'anchor_variables': {**{'ogas_fin_v4_b'+str(k): D(v) for k,v in cells.items()},
            'ogas_fin_v4_branch': branch, 'ogas_fin_v4_seq': sequence, 'ogas_fin_v4_result': 0},
        'countries': {a.country_ref: {'energy': book.ledger.cash.get(aid,D(0))}
                      for aid,a in book.ledger.accounts.items() if a.kind=='country'}}


class Port:
    def __init__(self):
        self.calls = []
        self.outcome = 'accepted'

    def lifecycle(self, controller):
        return controller, True

    def register(self, registration, controller):
        self.calls.append(('register',deepcopy(registration)))
        return 'confirmed'

    def publish(self, registration, controller):
        self.calls.append(('publish',deepcopy(registration)))
        return self.outcome


@pytest.fixture
def rig(tmp_path):
    r=Rig(tmp_path)
    for key in ('controller','actor','issuer_scope'):
        scope=getattr(r,key)
        setattr(r,key,scope.model_copy(update={'identity':scope.identity.model_copy(update={'build_id':BUILD})}))
    # The bounded on-machine bank is a small new market, not a migration of
    # every country of a full S-3 galaxy into its 16-country laboratory slots.
    old=r.service.market.ledger
    security=replace(old.securities[r.sid],issued=0)
    ids={old.control,security.issuer_account,security.treasury_account,
         r.legacy.country_accounts[str(r.country)],r.legacy.country_accounts['0']}
    book=Ledger(old.campaign,1,tuple(a for aid,a in old.accounts.items() if aid in ids),
        (security,),{aid:v for aid,v in old.cash.items() if aid in ids},{})
    r.market=Market(book)
    r.market.state=deepcopy(r.service.market.state)
    r.service.market=r.market
    r.window=r.window_for(r.controller)
    r.confirm()
    r.service.configure_issuer_terms(r.issuer_scope,r.window,r.sid,allow_issue=True)
    r.market=r.service.market
    r.layout={'reasons': [], 'countries': [], 'protected': []}
    _,r.layout=checked_project(r.market,r.layout)
    r.saves={'genesis':saved(r.market,r.layout)}
    r.port=Port()
    r.bridge=FinanceRuntimeBridge(r.service,r.port,lambda path:deepcopy(r.saves[path]),layout=r.layout)
    r.bridge.observe(r.controller,write_allowed=True)
    r.bridge.confirm_world(r.controller,r.window,'genesis',restored_market=r.market,sequence=1)
    yield r
    r.store.db.close()


def prepared(r):
    order,_=r.place()
    return r.prepare(order)


def test_register_publish_save_chain_and_no_retry(rig):
    r=rig
    bid,scope=prepared(r)
    old=r.service.market.fingerprint()
    result=r.bridge.publish(bid,scope,r.window,state=r.saves['genesis'],capacities=r.caps())
    assert result['status']=='pending_save'
    assert r.service.market.fingerprint()==old
    record=r.store.get(r.bridge.ns,bid)
    assert record['scope']==list(scope_fields(scope))
    assert record['scope'][0]=='finance_system_settlement'
    assert len(record['wire'])<=126
    after=Market.from_record(r.service.records[bid]['candidate'])
    r.saves['after']=saved(after,record['layout'],2)
    receipt=r.bridge.confirm_save(bid,'after')
    assert r.service.market.to_record()==after.to_record()
    assert r.service.trace(receipt['id'])
    with pytest.raises(LedgerError):
        r.bridge.publish(bid,scope,r.window,state=r.saves['after'],capacities=r.caps())
    assert [c[0] for c in r.port.calls]==['register','publish']


def test_receipt_checks_only_declared_slots_and_cash_legs(rig):
    r=rig
    bid,scope=prepared(r)
    r.bridge.publish(bid,scope,r.window,state=r.saves['genesis'],capacities=r.caps())
    record=r.store.get(r.bridge.ns,bid)
    candidate=Market.from_record(r.service.records[bid]['candidate'])
    state=saved(candidate,record['layout'],2)
    unused=next(slot for slot in range(512) if slot not in record['bank_slots'])
    state['anchor_variables']['ogas_fin_v4_b'+str(unused)]+=1
    state['countries'][999]={'energy':D(1234)}
    r.saves['after']=state
    receipt=r.bridge.confirm_save(bid,'after')
    assert receipt['id'] and r.service.records[bid]['status']=='confirmed_by_save'


@pytest.mark.parametrize('change',['declared_bank_slot','declared_cash_leg'])
def test_wrong_declared_batch_effect_is_not_confirmed(rig,change):
    r=rig
    bid,scope=prepared(r)
    r.bridge.publish(bid,scope,r.window,state=r.saves['genesis'],capacities=r.caps())
    record=r.store.get(r.bridge.ns,bid)
    candidate=Market.from_record(r.service.records[bid]['candidate'])
    state=saved(candidate,record['layout'],2)
    if change=='declared_bank_slot':
        state['anchor_variables']['ogas_fin_v4_b'+str(record['bank_slots'][0])]+=1
    else:
        state['countries'][record['cash_countries'][0]]['energy']+=1
    r.saves['after']=state
    with pytest.raises(LedgerError,match='bank_'):
        r.bridge.confirm_save(bid,'after')


@pytest.mark.parametrize('change',['generation','same_save','menu','branch'])
def test_reload_invalidates_scope_before_native(rig,change):
    r=rig;bid,scope=prepared(r)
    if change=='menu':
        r.bridge.observe(None,write_allowed=False)
    else:
        new=r.controller.model_copy(update={'world_generation':2}) if change=='generation' else r.controller
        r.bridge.observe(new,write_allowed=True)
        restored=Market.from_record(r.store.get(r.bridge.ns,'checkpoint')['market'])
        if change=='branch':
            restored.ledger.active_branch=2
            r.saves['reload']=saved(restored,r.layout,1,2)
        else:
            r.saves['reload']=r.saves['genesis']
        r.bridge.confirm_world(new,r.window_for(new),'reload',restored_market=restored,sequence=1)
    with pytest.raises(LedgerError):
        r.bridge.publish(bid,scope,r.window,state=r.saves['genesis'],capacities=r.caps())
    assert not r.port.calls


@pytest.mark.parametrize('corrupt',['bank','cash','sequence','sidecar'])
def test_save_mismatch_does_not_publish(rig,corrupt):
    r=rig;bid,scope=prepared(r)
    r.bridge.publish(bid,scope,r.window,state=r.saves['genesis'],capacities=r.caps())
    checkpoint=r.store.get(r.bridge.ns,bid)
    after=Market.from_record(r.service.records[bid]['candidate'])
    state=saved(after,checkpoint['layout'],2)
    if corrupt=='bank': state['anchor_variables']['ogas_fin_v4_b'+str(checkpoint['bank_slots'][0])]+=1
    elif corrupt=='cash': state['countries'][r.country]['energy']+=1
    elif corrupt=='sequence': state['anchor_variables']['ogas_fin_v4_seq']=1
    else:
        checkpoint['digest']='f'*64
        r.store.put(r.bridge.ns,bid,checkpoint)
    r.saves['bad']=state; before=r.service.market.to_record()
    with pytest.raises(LedgerError): r.bridge.confirm_save(bid,'bad')
    assert r.service.market.to_record()==before


def test_unknown_freezes_and_save_can_resolve_without_resend(rig):
    r=rig;bid,scope=prepared(r);r.port.outcome='unknown'
    assert r.bridge.publish(bid,scope,r.window,state=r.saves['genesis'],capacities=r.caps())['status']=='unknown'
    assert r.service.frozen
    row=r.store.get(r.bridge.ns,bid)
    r.saves['resolved']=saved(Market.from_record(r.service.records[bid]['candidate']),row['layout'],2)
    r.bridge.confirm_save(bid,'resolved')
    assert not r.service.frozen and len(r.port.calls)==2


def test_wrong_hmac_never_registers_native(rig):
    r=rig;bid,scope=prepared(r)
    with pytest.raises(LedgerError,match='invalid_system_scope'):
        r.bridge.publish(bid,replace(scope,signature='f'*64),r.window,
                         state=r.saves['genesis'],capacities=r.caps())
    assert not r.port.calls


def test_fresh_native_generation_cancels_before_transport(rig):
    r=rig;bid,scope=prepared(r)
    before=r.service.market.to_record()
    r.port.lifecycle=lambda controller:(controller.model_copy(update={'world_generation':2}),True)
    with pytest.raises(LedgerError):
        r.bridge.publish(bid,scope,r.window,state=r.saves['genesis'],capacities=r.caps())
    assert not r.port.calls and r.service.market.to_record()==before
    assert r.service.records[bid]['status']=='stale_world'


def test_real_native_port_encodes_and_logs_both_fixed_operations(rig,tmp_path):
    from types import SimpleNamespace
    from iag.platform.finance_runtime import LabNativePort
    r=rig;bid,scope=prepared(r)
    requests=[]
    class Client:
        def session_identity(self,**kwargs):
            return {'process_id':111,'world_identity':10,'world_generation':1,
                    'paused':True,'game_date':10}
        def _request(self,**kwargs):
            requests.append(kwargs)
            result='confirmed' if kwargs['target_fields'][0]=='finance_system_bind' else 'pending'
            return SimpleNamespace(outcome=SimpleNamespace(value=result),detail='test-substitute',target_echo='{}')
    registration={'scope':scope_fields(scope),'wire':[102,2,1,1,1,0,0,0,0,0],
        'token':'a'*64,'native_bind_request_id':'bind1','native_publish_request_id':'publish1'}
    port=LabNativePort(Client(),log_path=tmp_path/'native.jsonl')
    assert port.register(registration,r.controller)=='confirmed'
    assert port.publish(registration,r.controller)=='accepted'
    assert requests[0]['target_fields'][5:14]==scope_fields(scope)
    assert requests[1]['target_fields'][14:]==tuple(str(x)for x in registration['wire'])
    assert len((tmp_path/'native.jsonl').read_text().splitlines())==2
    assert all(row['paused_before'] for row in port.calls)


def test_lifecycle_uses_reloaded_local_country_and_invalidates_old_world(rig):
    from iag.platform.finance_runtime import LabNativePort
    r=rig
    class Client:
        def session_identity(self,**kwargs):
            return {'process_id':111,'world_identity':11,'world_generation':2,
                    'country_id':1,'paused':True,'game_date':10}
        def inspect_multiplayer_guard(self):
            return {'write_allowed':True}
    scope,allowed=LabNativePort(Client()).lifecycle(r.controller)
    assert allowed
    assert scope.identity.country_id==1
    assert scope.identity.world_identity==11
    assert scope.world_generation==2
    old=r.bridge.lifecycle
    r.bridge.observe(scope,write_allowed=allowed)
    assert r.bridge.lifecycle!=old
    assert r.service.binding is None
