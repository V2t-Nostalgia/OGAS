import asyncio
from types import SimpleNamespace as S
from uuid import uuid4

import pytest

from iag.platform.agreement_execution import AgreementExecution, FixedAgreementBackend, specifications
from iag.platform.execution import PlatformExecutor
from iag.platform.store import PlatformStore
from iag.stellaris.execution.action_registry import ActionRegistry
from iag.stellaris.execution.broker import ExecutionBroker
from iag.stellaris.state.state_index import WorldStateIndex
from ogas_galaxy_meeting.context import CountryIdentity, IdentityControl
from ogas_galaxy_meeting.service import create_service, SessionConfig
from ogas_galaxy_meeting.system.gameDate import GameDate

TERMS={'kind':'compensation','actor_country_id':0,'target_country_id':1,'resource':'energy','amount':50}


class Executor(PlatformExecutor):
    @property
    def broker(self): return self.actual_broker


@pytest.fixture
def lab(tmp_path):
    political=create_service(tmp_path/'political.db')
    political.configure_session(SessionConfig(session_id='s',start_date=GameDate(year=2200,month=1,day=1),
        countries=[CountryIdentity(country_id=str(c),display_name=str(c),mxid=f'@{c}:test',
            control=IdentityControl.HUMAN if c==0 else IdentityControl.LLM) for c in range(2)]))
    store=PlatformStore(tmp_path/'platform.db')
    index=WorldStateIndex('country=\n{\n0={type=default}\n1={type=default}\n}\n')
    observations=S(snapshot=S(index=index,identity=S(sha256='a'*64,campaign_id='s')),
        revision=1,timeline=1,game_date='2200.01.01',_lock=__import__('threading').RLock())
    action='agreement_compensation'
    config={c:{'execution_authorized':True,'allowed_actions':[action],'permission_revision':1} for c in range(2)}
    gate=S(check=lambda *a,**kw:None)
    executor=Executor(store,observations,gate,dict,lambda c:config[c])
    service=S(session_id='s',store=store,observations=observations,gate=gate,executor=executor,
        _diplomacy_participant=lambda c:True,
        autonomous_domain_allowed=lambda c,a:(config[c]['execution_authorized'],'not_authorized'))
    class Native:
        quotes=dispatches=verifies=0
        unknown=False
        revoke_after_quote=False
        @staticmethod
        def terms_digest(value):
            from iag.platform.fixed_agreement_native import FixedAgreementNative
            return FixedAgreementNative.terms_digest(value)
        def quote(self,terms,commitment):
            self.quotes+=1
            if self.revoke_after_quote: config[1]['permission_revision']+=1
            return {'quote_id':'b'*64,'source':{'campaign_id':'s','revision':1,'save_sha256':'a'*64,
                'game_date':'2200.01.01','source_kind':'save','native_state_sha256':None,
                'world_identity':None,'runtime_instance_id':None}, 'sequence':1}
        def dispatch(self,*args):
            self.dispatches+=1
            return {'status':'provisional_pending_save'}
        def verify(self,*args):
            self.verifies+=1
            return {'status':'uncertain','verified':False,'effect_observed':False} if self.unknown else {
                'status':'confirmed_by_save','verified':True,'effect_observed':True,'save_sha256':'c'*64}
    native=Native()
    backend=FixedAgreementBackend(service,native,enabled=True)
    executor.actual_broker=ExecutionBroker(registry=ActionRegistry(specifications()),backends=(backend,),
        application_action_types={'etc':frozenset((action,))},
        snapshot_validator=executor._validate_source,candidate_validator=executor._validate_snapshot)
    runner=AgreementExecution(service,political,backend,enabled=True)
    def agreement(decision='accept'):
        async def send():
            note=await political.execute_action('0',{'action':'mail_send','recipients':['1'],
                'request_id':str(uuid4()),'msg_type':'proposal','content':'50 energy',
                'payload':{'proposalType':'custom','terms':{'ogas_execution':TERMS},
                    'expiresAfter':{'year':2200,'month':2,'day':1}}})
            await political.execute_action('1',{'action':'mail_send','recipients':['0'],
                'request_id':str(uuid4()),'msg_type':'response','reply_to':note['mail_id'],
                'content':decision,'payload':{'decision':decision}})
        asyncio.run(send())
    yield S(political=political,store=store,config=config,native=native,runner=runner,
        backend=backend,executor=executor,observations=observations,agree=agreement)
    political.close();store.close()


def test_accepted_agreement_uses_shared_broker_ledger_and_saved_fulfillment(lab):
    lab.agree()
    result=lab.runner.tick(0)[0]
    assert result['status']=='confirmed_by_save'
    assert lab.native.dispatches==1 and lab.native.quotes==1
    receipt=lab.store.execution(result['request_id'])
    assert receipt['payload']['action']['action_type']=='agreement_compensation'
    assert receipt['result']['save_sha256']=='c'*64
    assert lab.political.list_commitments('0')[0]['state']=='fulfilled'
    assert lab.runner.tick(0)==[] and lab.native.dispatches==1


def test_denied_counterparty_causes_zero_native_calls_and_records_reason(lab):
    lab.agree();lab.config[1]['execution_authorized']=False
    result=lab.runner.tick(0)[0]
    assert result['status']=='blocked' and result['reason']=='not_authorized'
    assert lab.native.quotes==lab.native.dispatches==0
    assert lab.store.execution(result['request_id']) is None
    assert lab.political.list_commitments('0')[0]['state']=='active'


def test_revision_change_between_quote_and_submit_blocks_transfer(lab):
    lab.agree();lab.native.revoke_after_quote=True
    assert 'revision_changed' in lab.runner.tick(0)[0]['reason']
    assert lab.native.dispatches==0


def test_unknown_dispatch_is_not_requoted_or_resent(lab):
    lab.agree();lab.native.unknown=True
    first=lab.runner.tick(0)[0]
    second=lab.runner.tick(0)[0]
    assert first['request_id']==second['request_id']
    assert second['status']=='uncertain'
    assert lab.native.dispatches==lab.native.quotes==1 and lab.native.verifies==2
    assert lab.political.list_commitments('0')[0]['state']=='active'


def test_unknown_effect_reserves_actor_sequence_against_another_commitment(lab):
    lab.agree();lab.agree();lab.native.unknown=True
    results=lab.runner.tick(0)
    assert results[0]['status']=='uncertain'
    assert results[1]['status']=='blocked' and 'unresolved_effect' in results[1]['reason']
    assert lab.native.quotes==lab.native.dispatches==1


def test_old_timeline_cannot_replay_or_fulfill(lab):
    lab.agree();lab.native.unknown=True
    lab.runner.tick(0);lab.observations.timeline+=1
    assert lab.runner.tick(0)[0]['reason']=='agreement_save_timeline_changed'
    assert lab.native.dispatches==1 and lab.native.verifies==1


def test_rejected_proposal_and_disabled_runner_do_nothing(lab):
    lab.agree('reject')
    assert lab.runner.tick(0)==[]
    lab.agree();lab.runner.enabled=False
    assert lab.runner.tick(0)==[] and lab.native.quotes==0


def test_backend_rechecks_peer_revision_inside_shared_broker(lab):
    lab.agree()
    original=lab.executor.submit_prepared
    def revoke(action):
        lab.config[1]['permission_revision']+=1
        return original(action)
    lab.executor.submit_prepared=revoke
    result=lab.runner.tick(0)[0]
    assert result['status']=='rejected'
    assert lab.native.dispatches==0
    assert lab.native.verifies==0


def test_platform_normal_loop_is_inert_until_explicit_laboratory_install():
    from iag.platform.service import PlatformService
    calls=[]
    host=S(_desktop_native=True,_diplomacy=object(),_agreement_execution=None,errors={},
        _require_current_autonomy=lambda:calls.append('admission'),
        diplomacy_war=S(tick=lambda country:pytest.fail('legacy Native war route must stay disabled')))
    assert PlatformService._run_diplomacy_game_actions(host,0,date_synced=True)==[]
    assert calls==[]
    with pytest.raises(PermissionError,match='experiment_disabled'):
        PlatformService.install_experimental_agreement_execution(host,object())
    host._agreement_execution=S(tick=lambda country:[{'country':country,'status':'blocked'}])
    assert PlatformService._run_diplomacy_game_actions(host,0,date_synced=False)==[]
    assert PlatformService._run_diplomacy_game_actions(host,0,date_synced=True)==[{'country':0,'status':'blocked'}]
    assert calls==['admission']


def test_platform_loop_rechecks_current_admission_before_experimental_tick():
    from iag.platform.service import PlatformService
    def denied():raise PermissionError('current_session_not_authorized')
    host=S(_desktop_native=True,_diplomacy=object(),errors={},_require_current_autonomy=denied,
        _agreement_execution=S(tick=lambda c:pytest.fail('no experiment tick under closed admission')))
    assert PlatformService._run_diplomacy_game_actions(host,0,date_synced=True)[0]['status']=='blocked'
