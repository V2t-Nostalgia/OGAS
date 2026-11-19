from copy import deepcopy

import pytest

from iag.harness.contracts import AgentRole, ToolDefinition
from iag.harness.economic_detail import DETAIL_NAME, EconomicDetailProvider
from iag.harness.economic_observation import economic_projection
from iag.harness.planner import HimaPlanningService
from iag.harness.tests._fixtures import full_config, observation
from iag.harness.tests.test_economic_observation import state
from iag.harness.tools import LazyToolRegistry, ModelToolSession, ToolRegistryError


class Provider:
    def catalog(self, **kwargs):
        return [ToolDefinition(name='read_economy',domain='economy',application_id='economy_governance')]

    def invoke(self, **kwargs):
        return {'unchanged': True}


def setup(role=AgentRole.ECONOMY):
    obs = observation(domains=state()['domains']).model_copy(update={'snapshot_id':'snapshot'})
    obs = obs.model_copy(update={'state':state()})
    provider = EconomicDetailProvider(LazyToolRegistry(Provider()),obs)
    session = ModelToolSession(LazyToolRegistry(provider),session_id='s',country_id='c',role=role)
    return obs,provider,session


def test_pinned_detail_and_real_evidence_handoff():
    obs,provider,session = setup()
    obs.state['domains']['economy']['planets'][0]['metrics']['unemployed_raw'] = 99999
    response = session.handle(DETAIL_NAME,{'snapshot_id':'snapshot','planet_id':7,'fields':['unemployed_pops','construction']})['result']
    assert response['metrics']['unemployed_pops']['value'] == 300
    assert response['definitions']['unemployed_pops']['unit'] == 'pops'
    assert response['snapshot_id'] == 'snapshot'
    assert session.evidence()[-1]['result'] == response
    assert provider.invoke(session_id='s',country_id='c',name='read_economy',arguments={}) == {'unchanged':True}


@pytest.mark.parametrize('role',[AgentRole.MILITARY,AgentRole.DIPLOMACY,AgentRole.SUPREME])
def test_other_roles_cannot_discover_or_invoke(role):
    _,_,session = setup(role)
    assert DETAIL_NAME not in str(session.schemas())
    assert DETAIL_NAME not in str(session.capability_directory())
    with pytest.raises(ToolRegistryError):
        session.handle(DETAIL_NAME,{'snapshot_id':'snapshot','planet_id':7,'fields':['zones']})
    assert not session.registry.search(session_id='s',country_id='c',role=role,query=DETAIL_NAME)


@pytest.mark.parametrize('arguments',[
    {'snapshot_id':'old','planet_id':7,'fields':['zones']},
    {'snapshot_id':'snapshot','planet_id':999,'fields':['zones']},
    {'snapshot_id':'snapshot','planet_id':7,'fields':['../../military']},
    {'snapshot_id':'snapshot','planet_id':7,'fields':[]},
    {'snapshot_id':'snapshot','planet_id':7,'fields':['zones','zones']},
])
def test_invalid_reads_fail_closed(arguments):
    _,_,session = setup()
    with pytest.raises(ValueError):
        session.handle(DETAIL_NAME,arguments)


def test_unassigned_and_wrong_identity_have_no_tool():
    obs,provider,_ = setup()
    assert DETAIL_NAME not in str(provider.catalog(session_id='foreign',country_id='c'))
    assert DETAIL_NAME not in str(EconomicDetailProvider(LazyToolRegistry(None),obs).catalog(session_id='s',country_id='c'))


def test_normal_colonies_queue_identity_and_normalized_units():
    raw = state()
    p = raw['domains']['economy']['planets'][0]
    p['metrics'].update(stability=77,crime=0,free_housing_raw=343,free_amenities_raw=100)
    p['construction']['pending_items'][0]['building_id']='building_foundry_1'
    before=deepcopy(raw)
    out=economic_projection(raw,baseline={},game_date='2200.01.01')['domains']['economy']
    assert len(out['colonies'])==1
    assert out['colonies'][0]['metrics']['unemployed_pops']==300
    assert out['colonies'][0]['metrics']['stability']==77
    assert out['colonies'][0]['queue']['head']['building_id']=='building_foundry_1'
    assert 'housing_headroom' in out['colonies'][0]['development_signals']
    assert raw==before


def test_production_planner_wires_only_configured_detail_mode():
    obs,_,_=setup()
    for mode in ('full','summary','summary_detail'):
        planner=HimaPlanningService(full_config(economic_observation_mode=mode),
                                    tool_registry=LazyToolRegistry(Provider()))
        session=planner._tool_session(obs,AgentRole.ECONOMY)
        assert (DETAIL_NAME in session.loaded) == (mode=='summary_detail')
