"""Recovered Producer registers must survive into both candidate consumers."""
import copy
import sys
from pathlib import Path

import pytest

sys.path.insert(0,str(Path(__file__).parent/'sdk_recovery'))
sys.path.insert(0,str(Path(__file__).parents[1]/'research'))

from discover_availability_graph import producer_attestations
from script_candidates.constraints import World
from script_candidates.content import Content
from script_candidates.planner import plan_command
from sdk_recovery.callsite_arguments import apply_callsite_evidence
from test_script_candidates import command

from iag.stellaris.execution.native_candidates import (
    CandidateSnapshot,
    NativeCandidateService,
    compile_reference_recipe,
    sdk_value_domains,
)
from iag.stellaris.execution.native_relation_graph import RelationSchema
from iag.stellaris.execution.tests.test_native_candidates import fixture_graph
from iag.stellaris.execution.tests.test_native_relation_graph import schema


def producer_command(*, by_value=True, instruction_verified=True):
    cmd=command()
    field={'name': 'mode', 'kind': 'i32', 'linux_off': 28, 'confidence': 'direct_dataflow',
        'constructor_parameter_evidence': [{'constructor_rva': 0x2000,
            'parameter_index': 1, 'width': 4, 'dereferenced': True}]}
    if by_value:
        field['constructor_parameter_evidence'].append({'constructor_rva': 0x2000,
            'parameter_index': 0, 'width': 4, 'dereferenced': False})
    cmd['fields']=cmd['population_fields']=[field]
    sdk={'platform': 'linux-x86_64', 'build_id': 'a'*40, 'sha256': 'c'*64, 'commands': [cmd],
        'constructor_callsites': [{'instruction_verified': instruction_verified,
            'constructor_rva': 0x2000, 'caller': 'NativeProducer()', 'caller_rva': 0x1000, 'call_rva': 0x1010,
            'register_literals': {'rsi': {'value': 7, 'evidence_rva': 0x1005},
                                 'rdx': {'value': 4096, 'evidence_rva': 0x100a}}}]}
    apply_callsite_evidence(sdk)
    return sdk,cmd


def offline_values(sdk,cmd):
    result=plan_command(cmd,0,sdk,World(),Content(),{'sha256':'fixture'},
        {'rules':[]},{'guards':[]})
    assert result['native_is_valid_calls']==0
    return [row['bindings'][0]['value'] for row in result['candidates']]


def test_recovered_callsite_evidence_flows_to_service_and_offline_planner():
    sdk,cmd=producer_command()
    saved=copy.deepcopy(sdk)
    graph=fixture_graph()
    recipe=compile_reference_recipe(cmd,RelationSchema.from_evidence(schema()),actor_field=None,relations={})
    domains=sdk_value_domains(recipe,cmd,graph.identity)
    assert domains['mode'].values==(7,) and not domains['mode'].complete
    page=NativeCandidateService(lambda _:recipe).candidates(
        cmd['token_name'],0,CandidateSnapshot(graph,domains))
    assert [row.values['mode'] for row in page.candidates]==offline_values(sdk,cmd)==[7]
    assert page.gaps==('domain_incomplete:mode',)
    assert len(cmd['fields'][0]['callsite_parameter_evidence'])==2
    assert sdk==saved  # The discarded pointer is still retained as recovery evidence.


def test_pointer_literal_is_not_a_pointee_value_or_complete_empty_domain():
    sdk,cmd=producer_command(by_value=False)
    recipe=compile_reference_recipe(cmd,RelationSchema.from_evidence(schema()),actor_field=None,relations={})
    graph=fixture_graph()
    domains=sdk_value_domains(recipe,cmd,graph.identity)
    assert domains['mode'].values==() and not domains['mode'].complete
    page=NativeCandidateService(lambda _:recipe).candidates(
        cmd['token_name'],0,CandidateSnapshot(graph,domains))
    assert not page.candidates and page.status!='domain_empty'
    assert offline_values(sdk,cmd)==[]


def test_unverified_callsite_never_supplies_a_candidate():
    sdk,cmd=producer_command(instruction_verified=False)
    assert cmd['fields'][0]['callsite_parameter_evidence']==[]
    assert offline_values(sdk,cmd)==[]


def test_ogas012_producer_report_is_a_projection_of_the_consumed_sdk_field():
    sdk,cmd=producer_command()
    field=cmd['population_fields'][0]
    field.update(enum_type='FixtureEnum',token=0x42)
    rows=producer_attestations(sdk,[{'rva':0x1000,'kind':'session_post_producer'}])
    assert len(rows)==1 and rows[0]['literal_values']==[7]
    assert rows[0]['token_path']==[0x41,0x42]
    assert all(record['root_kinds']==['session_post_producer'] for record in rows[0]['evidence'])
    # Root classification is diagnostic, not another parameter or permission gate.
    for record in rows[0]['evidence']:
        assert {k:v for k,v in record.items() if k!='root_kinds'} in field['callsite_parameter_evidence']
    graph=fixture_graph()
    recipe=compile_reference_recipe(cmd,RelationSchema.from_evidence(schema()),actor_field=None,relations={})
    domains=sdk_value_domains(recipe,cmd,graph.identity)
    page=NativeCandidateService(lambda _:recipe).candidates(
        cmd['token_name'],0,CandidateSnapshot(graph,domains))
    assert [row.values['mode'] for row in page.candidates]==rows[0]['literal_values']
    assert not domains['mode'].complete


def test_dynamic_producer_attestation_is_not_a_current_parameter_or_empty_domain():
    sdk,cmd=producer_command()
    field=cmd['population_fields'][0]
    field.update(enum_type='FixtureEnum',token=0x42)
    by_value=next(record for record in field['callsite_parameter_evidence'] if record['dereferenced'] is False)
    field['callsite_parameter_evidence']=[dict(by_value,literal=None)]
    rows=producer_attestations(sdk,[])
    assert rows[0]['literal_values']==[] and rows[0]['dynamic_sources']
    graph=fixture_graph()
    recipe=compile_reference_recipe(cmd,RelationSchema.from_evidence(schema()),actor_field=None,relations={})
    domains=sdk_value_domains(recipe,cmd,graph.identity)
    page=NativeCandidateService(lambda _:recipe).candidates(
        cmd['token_name'],0,CandidateSnapshot(graph,domains))
    assert not page.candidates and page.status!='domain_empty'
    assert not domains['mode'].complete


@pytest.mark.parametrize('marker',[{}, {'dereferenced':None}, {'dereferenced':0},
                                 {'dereferenced':''}, {'dereferenced':'false'}])
def test_unknown_argument_passing_mode_cannot_supply_a_scalar(marker):
    sdk,cmd=producer_command()
    field=cmd['fields'][0]
    field['callsite_parameter_evidence']=[dict(literal={'value':7},**marker)]
    graph=fixture_graph()
    recipe=compile_reference_recipe(cmd,RelationSchema.from_evidence(schema()),actor_field=None,relations={})
    domains=sdk_value_domains(recipe,cmd,graph.identity)
    assert domains['mode'].values==() and not domains['mode'].complete
    page=NativeCandidateService(lambda _:recipe).candidates(
        cmd['token_name'],0,CandidateSnapshot(graph,domains))
    assert not page.candidates and page.status!='domain_empty'
    assert offline_values(sdk,cmd)==[]
