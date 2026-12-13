import asyncio
from functools import wraps
from uuid import uuid4

import pytest
from pydantic import TypeAdapter, ValidationError

from ogas_galaxy_meeting.context import CountryIdentity, IdentityControl
from ogas_galaxy_meeting.service import create_service, SessionConfig, DiplomacyError
from ogas_galaxy_meeting.system.agreementExecution import ConfirmedAgreementEffect, ExecutionTerms
from ogas_galaxy_meeting.system.gameDate import GameDate


TERMS = {'kind':'compensation','actor_country_id':0,'target_country_id':1,'resource':'energy','amount':50}


@pytest.fixture
def service(tmp_path):
    service=create_service(tmp_path/'agreements.sqlite3')
    service.configure_session(SessionConfig(session_id='agreement-session',
        start_date=GameDate(year=2200,month=2,day=2),countries=[
            CountryIdentity(country_id='0',display_name='Player',mxid='@player:local',control=IdentityControl.HUMAN),
            CountryIdentity(country_id='1',display_name='Partner',mxid='@partner:local',control=IdentityControl.LLM,model_role='diplomacy')]))
    yield service
    service.close()


def payload(**extra):
    return {'request_id':str(uuid4()),'counterparty_ids':['1'],'text':'Pay 50 energy',
            'provenance':{'kind':'formal_note','reference':'formal-proposal'},**extra}


@pytest.mark.parametrize('change',[{'actor_country_id':True},{'target_country_id':0xFFFFFFFF},
    {'target_country_id':0},{'amount':True},{'amount':0},{'amount':100001},{'amount':1.5},
    {'effect_name':'arbitrary'},{'script':'effect yes'},{'resource':'custom_resource'}])
def test_execution_terms_are_bounded_and_not_script_input(change):
    with pytest.raises(ValidationError):TypeAdapter(ExecutionTerms).validate_python({**TERMS,**change})


def test_legacy_commitment_keeps_shape_and_manual_evidence(service):
    request=payload()
    row=service.record_commitment('0',request)
    assert 'execution'not in row
    done=service.update_commitment('0',{'commitment_id':row['commitment_id'],'state':'fulfilled',
                                      'evidence':{'kind':'formal_note','reference':'legacy-evidence'}})
    assert done['state']=='fulfilled'
    assert service.record_commitment('0',request)['state']=='fulfilled'


def test_terms_persist_and_reused_id_cannot_change_terms(service):
    request=payload(execution=TERMS)
    row=service.record_commitment('0',request)
    assert row['execution']==TERMS
    assert service.list_commitments('1',include_counterparties=True)[0]['execution']==TERMS
    assert service.record_commitment('0',request)==row
    with pytest.raises(DiplomacyError,match='immutable'):
        service.record_commitment('0',{**request,'execution':{**TERMS,'amount':51}})
    assert service.list_commitments('0')[0]['execution']==TERMS


def test_terms_must_match_owner_and_counterparty(service):
    with pytest.raises(ValidationError,match='owner'):
        service.record_commitment('0',payload(execution={**TERMS,'actor_country_id':1,'target_country_id':0}))
    assert service.list_commitments('0')==[]


def test_model_cannot_mark_executable_commitment_fulfilled(service):
    row=service.record_commitment('0',payload(execution=TERMS))
    with pytest.raises(DiplomacyError,match='save-confirmed'):
        service.update_commitment('0',{'commitment_id':row['commitment_id'],'state':'fulfilled',
                                      'evidence':{'kind':'game_save','reference':'fabricated'}})
    assert service.list_commitments('0')[0]['state']=='active'


def test_internal_confirmation_binds_terms_session_and_save_and_deduplicates(service):
    row=service.record_commitment('0',payload(execution=TERMS))
    fields={'commitment_id':row['commitment_id'],'session_id':'agreement-session','request_id':'broker-1',
            'execution':TERMS,'status':'confirmed_by_save','verified':True,'effect_observed':True,'save_sha256':'a'*64}
    from ogas_galaxy_meeting.service import DiplomacyPermissionError
    for altered in ({'session_id':'other'},{'execution':{**TERMS,'amount':51}}):
        with pytest.raises(DiplomacyPermissionError):
            service._confirm_commitment_effect(ConfirmedAgreementEffect(**{**fields,**altered}))
        assert service.list_commitments('0')[0]['state']=='active'
    for altered in ({'verified':False},{'effect_observed':False},{'status':'pending_save'}):
        with pytest.raises(ValidationError):ConfirmedAgreementEffect(**{**fields,**altered})
    receipt=ConfirmedAgreementEffect(**fields)
    done=service._confirm_commitment_effect(receipt)
    assert done['state']=='fulfilled'and len(done['fulfillment'])==1
    assert service._confirm_commitment_effect(receipt)==done
    with pytest.raises(DiplomacyError,match='different fulfillment'):
        service._confirm_commitment_effect(ConfirmedAgreementEffect(**{**fields,'request_id':'broker-2'}))


def async_test(fn):
    @wraps(fn)
    def run(*args, **kwargs):
        return asyncio.run(fn(*args, **kwargs))
    return run


async def proposal(service, **overrides):
    return await service.execute_action('0', {'action':'mail_send','recipients':['1'],
        'msg_type':'proposal','content':'Pay 50 energy','request_id':str(uuid4()),
        'payload':{'proposalType':'custom','terms':{'ogas_execution':TERMS},
                   'expiresAfter':{'year':2200,'month':2,'day':3}}, **overrides})


async def response(service, note, decision='accept', **extra):
    return await service.execute_action('1', {'action':'mail_send','recipients':['0'],
        'msg_type':'response','content':decision,'request_id':str(uuid4()),'reply_to':note['mail_id'],
        'payload':{'decision':decision, **extra}})


@async_test
async def test_delivered_acceptance_creates_one_persistent_intent_without_game_authority(service):
    note=await proposal(service)
    assert service._accepted_execution_commitments('0')==[]
    reply=await response(service,note)
    intents=service._accepted_execution_commitments('0')
    assert len(intents)==1 and intents==service._accepted_execution_commitments('1')
    row=intents[0]['commitment']
    assert row['state']=='active' and row['execution']==TERMS
    assert intents[0]['acceptance']['acceptance_id']==reply['mail_id']
    assert row['fulfillment']==[]
    mail=service.outbox[reply['mail_id']]['mail']
    from ogas_galaxy_meeting.mail.types import mail_adaptor
    service._record_accepted_agreement(mail_adaptor.validate_python(mail))
    assert service._accepted_execution_commitments('0')==intents
    reopened=create_service(service.storage_path)
    try: assert reopened._accepted_execution_commitments('0')==intents
    finally: reopened.close()


@async_test
@pytest.mark.parametrize('decision',['reject','counter','acknowledge'])
async def test_non_acceptance_generates_no_intent(service,decision):
    note=await proposal(service)
    await response(service,note,decision)
    assert service.list_commitments('0')==[]


@async_test
async def test_expired_offer_and_altered_acceptance_do_not_create_intent(service):
    note=await proposal(service)
    with pytest.raises(DiplomacyError,match='cannot replace'):
        await response(service,note,counterTerms={'amount':1})
    service.current_date=GameDate(year=2200,month=2,day=4)
    await response(service,note)
    assert service._accepted_execution_commitments('0')==[]


def test_unilateral_record_cannot_forge_platform_acceptance(service):
    service.record_commitment('0',payload(execution=TERMS,
        provenance={'kind':'accepted_formal_proposal','reference':'fake','detail':'fake-acceptance'}))
    assert service._accepted_execution_commitments('0')==[]


@async_test
async def test_ambiguous_parties_rejected_before_delivery(service):
    from ogas_galaxy_meeting.service import DiplomacyPermissionError
    with pytest.raises(DiplomacyPermissionError,match='exact bilateral'):
        await proposal(service,payload={'proposalType':'custom','terms':{'ogas_execution':
            {**TERMS,'actor_country_id':1,'target_country_id':0}},
            'expiresAfter':{'year':2200,'month':2,'day':3}})
    assert service.outbox=={}
