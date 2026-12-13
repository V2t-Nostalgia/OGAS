from decimal import Decimal
import hashlib
from types import SimpleNamespace as S

import pytest
from pydantic import TypeAdapter

from iag.platform.fixed_agreement_native import BUILD, SDK, FixedAgreementNative, country_state
from iag.stellaris.state.state_index import WorldStateIndex
from ogas_galaxy_meeting.system.agreementExecution import ExecutionTerms


@pytest.fixture
def channel():
    state={0:{'energy':Decimal(200)},1:{'energy':Decimal(20)}}
    variables={0:{'ogas_modfx_seq':0},1:{}}
    observations=S(revision=0,game_date='2200.01.01')
    frame={'process_id':123,'world_identity':456,'world_generation':3,'game_date':100,'paused':True,'country_id':0}
    bindings={c:{'country_id':c,'world_identity':456,'instance_id':42,'token':str(c)*64,
        'platform':'windows-x64','build_id':BUILD,'sdk_fingerprint':SDK,'pid':123,'start_ticks':'123456',
        'world_generation':3, 'execution_scope':{'schema_version':'ogas.execution_scope.v1',
            'kind':'local_player' if c==0 else 'managed_empire','world_generation':3,
            'claim_sequence':0 if c==0 else 7}} for c in (0,1)}
    terms=TypeAdapter(ExecutionTerms).validate_python({'kind':'compensation','actor_country_id':0,
        'target_country_id':1,'resource':'energy','amount':50})
    def capture():
        text='country=\n{\n'
        for c in (0,1):
            text+=str(c)+'=\n{\ntype=default\nmodules={standard_economy_module={resources={'+\
                ' '.join(k+'='+str(v) for k,v in state[c].items())+'}}}\n'+\
                '\n'.join(k+'='+str(v) for k,v in variables[c].items())+'\n}\n'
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
        def _request(self,**kw):
            self.calls.append(kw)
            wire=kw['target_fields'];op,actor,target,kind,amount,_,seq,_,_=map(int,wire[6:])
            values=variables[actor]
            values.update(ogas_modfx_op=op,ogas_modfx_result=0,
                          ogas_modfx_request_actor=actor,ogas_modfx_request_target=target,
                          ogas_modfx_request_kind=kind,ogas_modfx_request_amount=amount)
            if op==7:
                values.update(ogas_agreement_quote_nonce=seq,ogas_agreement_quote_target=target,
                    ogas_agreement_quote_kind=kind,ogas_agreement_quote_amount=amount,
                    ogas_agreement_payer_quoted=state[actor]['energy'],
                    ogas_agreement_receiver_quoted=state[target]['energy'],ogas_agreement_cap_quoted=1000)
            elif op==8:
                state[actor]['energy']-=amount;state[target]['energy']+=amount
                values['ogas_modfx_seq']=seq
            return S(outcome=S(value='pending'),detail='returned',model_dump=lambda **kw:{'outcome':'pending'})
    client=Client();client.calls=[]
    capture()
    port=FixedAgreementNative(client,observations,bindings.__getitem__,capture)
    return S(port=port,client=client,state=state,variables=variables,frame=frame,bindings=bindings,
             terms=terms,observations=observations,capture=capture)


def test_quote_precedes_business_transfer_and_save_confirmation(channel):
    c=channel
    quote=c.port.quote(c.terms,'commitment')
    assert quote['cost']['payer_before']=='200' and quote['cost']['receiver_before']=='20'
    assert quote['cost']['amount']==50 and c.state[0]['energy']==200
    assert c.client.calls[0]['target_fields'][0]=='agreement_fixed_effect'
    assert c.client.calls[0]['target_fields'][5]==c.bindings[1]['token']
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
    with pytest.raises(PermissionError,match='agreement_exact_paused_single_player_required'):
        channel.port.frame()
    assert channel.client.calls==[]


@pytest.mark.parametrize('change',[{'world_generation':4},{'world_identity':457},{'process_id':124}])
def test_generation_process_or_world_change_refuses_dispatch(channel,change):
    c=channel;quote=c.port.quote(c.terms,'commitment');c.frame.update(change)
    with pytest.raises(ValueError,match='world_or_generation'):
        c.port.dispatch(c.terms,quote,'request')
    assert len(c.client.calls)==1 and c.state[0]['energy']==200


def test_receiver_cap_and_payer_shortage_are_execution_before_refusals(channel):
    c=channel;c.state[0]['energy']=Decimal(49)
    with pytest.raises(ValueError,match='insufficient'):
        c.port.quote(c.terms,'commitment')
    assert c.state[0]['energy']==49
    c.state[0]['energy']=Decimal(200);c.state[1]['energy']=Decimal(980)
    with pytest.raises(ValueError,match='insufficient'):
        c.port.quote(c.terms,'commitment')
    assert c.state[1]['energy']==980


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


def test_wrong_peer_binding_stops_before_native_quote(channel):
    c=channel;c.bindings[1]['country_id']=2
    with pytest.raises(PermissionError,match='scope_mismatch'):
        c.port.quote(c.terms,'commitment')
    assert c.client.calls==[]


def test_quote_cannot_turn_an_unclaimed_country_into_managed_scope(channel):
    c=channel;c.bindings[1]['execution_scope']={'kind':'local_player','world_generation':3,'claim_sequence':0}
    with pytest.raises(PermissionError,match='scope_mismatch'):
        c.port.quote(c.terms,'commitment')
    assert c.client.calls==[]


def test_scope_claim_revision_change_after_quote_prevents_dispatch(channel):
    c=channel;offer=c.port.quote(c.terms,'commitment')
    c.bindings[1]['execution_scope']['claim_sequence']=8
    with pytest.raises(PermissionError,match='scope_changed_after_quote'):
        c.port.dispatch(c.terms,offer,'request')
    assert len(c.client.calls)==1
