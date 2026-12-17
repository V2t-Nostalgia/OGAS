from decimal import Decimal
import hashlib
from types import SimpleNamespace as S

import pytest
from pydantic import TypeAdapter

from iag.platform.fixed_agreement_native import BUILD, SDK, FixedAgreementNative, country_state
from iag.stellaris.state.state_index import WorldStateIndex
from ogas_galaxy_meeting.system.agreementExecution import ExecutionTerms


@pytest.fixture
def channel(monkeypatch):
    state={0:{'energy':Decimal(200)},1:{'energy':Decimal(20)}}
    observations=S(revision=0,game_date='2200.01.01')
    frame={'process_id':123,'world_identity':456,'world_generation':3,'game_date':100,'paused':False,'country_id':0}
    bindings={0:{'token':'a'*64}}
    terms=TypeAdapter(ExecutionTerms).validate_python({'kind':'compensation','actor_country_id':0,
        'target_country_id':1,'resource':'energy','amount':50})
    def capture():
        text='country=\n{\n'
        for c in (0,1):
            text+=str(c)+'=\n{\ntype=default\nmodules={standard_economy_module={resources={'+\
                ' '.join(k+'='+str(v) for k,v in state[c].items())+'}}}\n'+'\n}\n'
        text+='}\n'
        snapshot=S(identity=S(sha256=hashlib.sha256(text.encode()).hexdigest(),campaign_id='s'),
                   index=WorldStateIndex(text))
        observations.snapshot=snapshot;observations.revision+=1
        return snapshot
    class Client:
        calls=[]
        def describe_recovered_commands(self,**kw): return S(build_id=BUILD,sdk_fingerprint=SDK,instance_id=42)
        def session_identity(self,**kw): return dict(frame)
        def inspect_multiplayer_guard(self): return {'write_allowed':True,'sticky_locked':False}
    class Play:
        def execute_instance(self, instance, *, request_id):
            assert instance=='issued'
            state[0]['energy']-=50
            state[1]['energy']+=50
            return S(status='provisional_pending_save',outcome_tier='accepted_unverified')
    def query(play, *, action_type, target, **kwargs):
        client.calls.append((action_type,target))
        return {'instances':[{'instance_id':'issued'}]}
    monkeypatch.setattr('iag.platform.fixed_agreement_native.query_native_actions',query)
    client=Client();client.calls=[]
    capture()
    port=FixedAgreementNative(client,observations,bindings.__getitem__,capture,lambda country,action:Play())
    return S(port=port,client=client,state=state,frame=frame,bindings=bindings,
             terms=terms,observations=observations,capture=capture)


def test_quote_precedes_business_transfer_and_save_confirmation(channel):
    c=channel
    quote=c.port.quote(c.terms,'commitment')
    assert quote['cost']=={'amount':50,'resource':'energy'} and c.state[0]['energy']==200
    assert c.client.calls==[('offer_trade_deal',dict(target_country_id=1,resource='energy',amount=50,years=0))]
    assert c.port.dispatch(c.terms,quote,'request')['status']=='provisional_pending_save'
    result=c.port.verify(c.terms.model_dump(),quote,'request')
    assert result['status']=='confirmed_by_save' and result['save_sha256']!=quote['source']['save_sha256']
    assert c.state[0]['energy']==150 and c.state[1]['energy']==70


@pytest.mark.parametrize('field,value', [
    ('build_id','sha256:'+'0'*64),
    ('sdk_fingerprint','5c2c72d53f2309443709616e7c99fc77edb87be34cb1c0e1cc00a839d75f6721'),
    ('sdk_fingerprint','0'*64),
])
def test_generated_exact_identity_still_rejects_unmatched_runtime_catalog(channel,field,value):
    catalog={'build_id':BUILD,'sdk_fingerprint':SDK,'instance_id':42}
    catalog[field]=value
    channel.client.describe_recovered_commands=lambda **kw:S(**catalog)
    with pytest.raises(PermissionError,match='agreement_session_unavailable'):
        channel.port.frame()
    assert channel.client.calls==[]


@pytest.mark.parametrize('change',[{'world_generation':4},{'world_identity':457},{'process_id':124}])
def test_generation_process_or_world_change_refuses_dispatch(channel,change):
    c=channel;quote=c.port.quote(c.terms,'commitment');c.frame.update(change)
    with pytest.raises(ValueError,match='world_or_generation'):
        c.port.dispatch(c.terms,quote,'request')
    assert len(c.client.calls)==1 and c.state[0]['energy']==200


def test_only_declared_resource_determines_saved_fulfillment(channel):
    c=channel;c.state[0]['physics_research']=Decimal('12.82836')
    quote=c.port.quote(c.terms,'commitment');c.port.dispatch(c.terms,quote,'request')
    c.state[0]['physics_research']=Decimal('26.04209')
    result=c.port.verify(c.terms.model_dump(),quote,'request')
    assert result['status']=='confirmed_by_save' and result['effect_observed'] is True


@pytest.mark.parametrize('country', [0, 1])
def test_wrong_declared_resource_delta_is_not_confirmed(channel,country):
    c=channel
    quote=c.port.quote(c.terms,'commitment');c.port.dispatch(c.terms,quote,'request')
    c.state[country]['energy']+=1
    result=c.port.verify(c.terms.model_dump(),quote,'request')
    assert result['status']=='uncertain' and result['effect_observed'] is False
